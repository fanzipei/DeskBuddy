/* CalendarPet for Waveshare ESP32-S3-RLCD-4.2 (N16R8).
 * Uses the vendor ST7305/ST7306 panel initialization. Apache-2.0.
 * Wire protocol: see docs/PROTOCOL.md. No Wi-Fi connection is used.
 */
#include <Arduino.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>
#include <BLESecurity.h>
#include <Preferences.h>
#include <Wire.h>
#include <sys/time.h>
#include <nvs_flash.h>
#include "ST7305_U8g2.h"

constexpr char SERVICE_UUID[] = "9a5e0001-24dc-4d20-8aa1-65e6b402c73d";
constexpr char WRITE_UUID[] = "9a5e0002-24dc-4d20-8aa1-65e6b402c73d";
constexpr char STATUS_UUID[] = "9a5e0003-24dc-4d20-8aa1-65e6b402c73d";
constexpr size_t FRAME_SIZE = 38 * 400;
constexpr int WIDTH = 300, HEIGHT = 400;

ST7305_U8g2 lcd(11, 12, 5, 40, 41);
U8G2 *gfx;
Preferences prefs;
BLECharacteristic *statusChar;
SemaphoreHandle_t frameLock;
uint8_t incomingFrame[FRAME_SIZE];
uint8_t displayedFrame[FRAME_SIZE];
uint32_t frameId = 0, expectedCRC = 0, lastFrameCRC = 0;
size_t received = 0;
size_t frameLength = FRAME_SIZE;
uint8_t incomingRotation = 0, displayedRotation = 0;
bool receiving = false, persistFrame = false, haveFrame = false;
volatile bool pendingFrame = false, bleConnected = false;
volatile bool restartAdvertising = false;
uint32_t lastDataMillis = 0, syncedEpoch = 0;

#include "CalendarStatus.h"
uint8_t statusCode = 0;
uint32_t statusId = 0, statusCRC = 0;

uint32_t read32(const uint8_t *p) {
  return uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}
uint32_t crc32(const uint8_t *data, size_t len) {
  uint32_t crc = 0xffffffff;
  for (size_t i = 0; i < len; ++i) {
    crc ^= data[i];
    for (int b = 0; b < 8; ++b) crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
  }
  return ~crc;
}
void report(uint8_t code, uint32_t id, uint32_t crc = 0) {
  statusCode = code; statusId = id; statusCRC = crc;
  uint8_t reply[13];
  reply[0] = code;
  for (int i = 0; i < 4; i++) {
    reply[i + 1] = (id >> (i * 8)) & 255;
    reply[i + 5] = (crc >> (i * 8)) & 255;
  }
  reply[9] = batteryMillivolts & 255; reply[10] = (batteryMillivolts >> 8) & 255;
  reply[11] = batteryPercent < 0 ? 255 : batteryPercent; reply[12] = bleConnected;
  statusChar->setValue(reply, sizeof(reply));
  if (bleConnected) statusChar->notify();
}

uint8_t bcd(int v) { return ((v / 10) << 4) | (v % 10); }
int unbcd(uint8_t v) { return (v >> 4) * 10 + (v & 15); }
void rtcSet(uint32_t epoch) {
  time_t stamp = epoch;
  struct tm utc;
  gmtime_r(&stamp, &utc);
  Wire.beginTransmission(0x51);
  Wire.write(4);
  Wire.write(bcd(utc.tm_sec)); Wire.write(bcd(utc.tm_min)); Wire.write(bcd(utc.tm_hour));
  Wire.write(bcd(utc.tm_mday)); Wire.write(utc.tm_wday); Wire.write(bcd(utc.tm_mon + 1));
  Wire.write(bcd(utc.tm_year - 100));
  Wire.endTransmission();
}
bool rtcRead() {
  Wire.beginTransmission(0x51); Wire.write(4);
  if (Wire.endTransmission() != 0 || Wire.requestFrom(0x51, 7) != 7) return false;
  uint8_t data[7]; for (auto &v : data) v = Wire.read();
  if (data[0] & 0x80) return false;
  struct tm utc = {};
  utc.tm_sec = unbcd(data[0] & 0x7f); utc.tm_min = unbcd(data[1] & 0x7f);
  utc.tm_hour = unbcd(data[2] & 0x3f); utc.tm_mday = unbcd(data[3] & 0x3f);
  utc.tm_mon = unbcd(data[5] & 0x1f) - 1; utc.tm_year = unbcd(data[6]) + 100;
  if (utc.tm_year < 125 || utc.tm_mon < 0 || utc.tm_mon > 11 || utc.tm_mday < 1 || utc.tm_mday > 31) return false;
  // Temporarily use UTC when translating the hardware RTC to Unix time.
  setenv("TZ", "UTC0", 1); tzset();
  time_t stamp = mktime(&utc);
  setenv("TZ", "CST-8", 1); tzset();
  timeval tv = {stamp, 0}; settimeofday(&tv, nullptr);
  return true;
}
void setClock(uint32_t epoch) {
  if (epoch < 1735689600) return;
  timeval tv = {time_t(epoch), 0}; settimeofday(&tv, nullptr);
  syncedEpoch = epoch;
  // RTC I2C operations run on the main thread after a frame is committed.
}

#include "CalendarUi.h"

class RxCallbacks : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic *characteristic) override {
    auto value = characteristic->getValue();
    const uint8_t *p = reinterpret_cast<const uint8_t *>(value.c_str());
    size_t len = value.length();
    if (len < 1 || xSemaphoreTake(frameLock, pdMS_TO_TICKS(200)) != pdTRUE) return;
    uint8_t kind = p[0];
    uint32_t id = len >= 5 ? read32(p + 1) : 0;
    if (kind == 1 && len == 18) {
      uint8_t rotation = (p[17] >> 1) & 3;
      size_t length = read32(p + 5);
      if (pendingFrame || metadataReceiving || metadataPending || length != (rotation % 2 ? 15000 : FRAME_SIZE)) {
        report(128, id);
      } else {
        frameId = id; expectedCRC = read32(p + 9); received = 0; frameLength = length;
        incomingRotation = rotation;
        incomingDark = (p[17] & 8) != 0;
        setClock(read32(p + 13)); persistFrame = (p[17] & 1) != 0;
        receiving = true; lastDataMillis = millis(); report(1, id);
      }
    } else if (kind == 2 && len > 7 && receiving && id == frameId) {
      size_t offset = size_t(p[5]) | (size_t(p[6]) << 8);
      size_t count = len - 7;
      if (offset != received || offset + count > frameLength) {
        receiving = false; report(129, id);
      } else {
        memcpy(incomingFrame + offset, p + 7, count); received += count; lastDataMillis = millis();
      }
    } else if (kind == 3 && len == 5 && receiving && id == frameId) {
      if (received != frameLength || crc32(incomingFrame, frameLength) != expectedCRC) {
        receiving = false; report(130, id);
      } else {
        receiving = false; pendingFrame = true;
      }
    } else if (kind == 5 && len == 13) {
      size_t length = read32(p + 5);
      if (!metadataBuffer || receiving || pendingFrame || metadataPending || !length || length > MAX_CALENDAR_DATA) {
        report(136, id);
      } else {
        metadataId = id; metadataLength = length; metadataCRC = read32(p + 9); metadataReceived = 0;
        metadataReceiving = true; metadataLastMillis = millis(); report(3, id);
      }
    } else if (kind == 6 && len > 9 && metadataReceiving && id == metadataId) {
      size_t offset = read32(p + 5), count = len - 9;
      if (offset != metadataReceived || offset + count > metadataLength) {
        metadataReceiving = false; report(136, id);
      } else {
        memcpy(metadataBuffer + offset, p + 9, count); metadataReceived += count; metadataLastMillis = millis();
      }
    } else if (kind == 7 && len == 5 && metadataReceiving && id == metadataId) {
      metadataReceiving = false;
      if (metadataReceived != metadataLength || crc32(metadataBuffer, metadataLength) != metadataCRC) report(136, id);
      else metadataPending = true;
    } else if (kind == 8 && len == 17) {
      char token[17]; memcpy(token, p + 1, 16); token[16] = 0;
      if (validHex(token, 16)) { memcpy(deleteAckToken, token, 17); deleteAckPending = true; }
    } else {
      report(131, id);
    }
    xSemaphoreGive(frameLock);
  }
};

class ServerCallbacks : public BLEServerCallbacks {
  void onConnect(BLEServer *server) override { bleConnected = true; Serial.println("BLE connected"); }
  void onDisconnect(BLEServer *server) override {
    bleConnected = false; restartAdvertising = true;
    if (xSemaphoreTake(frameLock, pdMS_TO_TICKS(200)) == pdTRUE) {
      receiving = false; metadataReceiving = false; xSemaphoreGive(frameLock);
    }
    Serial.println("BLE disconnected");
  }
};

void applyRotation(uint8_t rotation) {
  const u8g2_cb_t *rotations[] = {U8G2_R0, U8G2_R1, U8G2_R2, U8G2_R3};
  gfx->setDisplayRotation(rotations[rotation & 3]);
}
void drawBitmap(const uint8_t *bitmap, uint8_t rotation) {
  applyRotation(rotation);
  int width = rotation % 2 ? 400 : 300;
  int height = rotation % 2 ? 300 : 400;
  int stride = (width + 7) / 8;
  gfx->clearBuffer(); gfx->setDrawColor(1);
  for (int y = 0; y < height; ++y) {
    for (int x = 0; x < width; ++x) {
      if (bitmap[y * stride + x / 8] & (0x80 >> (x % 8))) gfx->drawPixel(x, y);
    }
  }
  drawStatusHeader(); gfx->sendBuffer();
}

void drawWelcome() {
  gfx->clearBuffer();
  gfx->setFont(u8g2_font_helvB18_tf);
  gfx->drawStr(26, 50, "Calendar Pet");
  gfx->setFont(u8g2_font_7x14_tf);
  gfx->drawStr(26, 84, "Your days, gently kept.");
  gfx->drawRFrame(26, 118, 248, 154, 14);
  gfx->drawBox(26, 118, 248, 32);
  gfx->setFont(u8g2_font_helvB24_tf);
  gfx->drawStr(124, 225, "Hi");
  gfx->setFont(u8g2_font_7x14_tf);
  gfx->drawStr(26, 313, "Open the PC companion.");
  gfx->drawStr(26, 338, "Bluetooth: CalendarPet-S3");
  gfx->drawStr(26, 365, "Ctrl + Alt + P to add plans");
  sendThemedBuffer();
}

void drawOfflineCalendar() {
  time_t stamp = time(nullptr);
  if (stamp < 1735689600) return;
  struct tm today; localtime_r(&stamp, &today);
  applyRotation(displayedRotation);
  bool landscape = displayedRotation % 2;
  int width = landscape ? 400 : 300;
  int height = landscape ? 300 : 400;
  gfx->clearBuffer();
  char text[64];
  gfx->setFont(u8g2_font_helvB18_tf);
  snprintf(text, sizeof(text), "%04d / %02d", today.tm_year + 1900, today.tm_mon + 1);
  gfx->drawStr(22, 40, text);
  gfx->setFont(landscape ? u8g2_font_helvB18_tf : u8g2_font_logisoso50_tn);
  snprintf(text, sizeof(text), "%02d", today.tm_mday); gfx->drawStr(landscape ? 275 : 22, landscape ? 40 : 110, text);
  gfx->setFont(u8g2_font_7x14_tf);
  const char *days[] = {"Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"};
  gfx->drawStr(landscape ? 330 : 150, landscape ? 38 : 94, days[today.tm_wday]);
  gfx->drawHLine(20, landscape ? 58 : 130, width - 40);
  for (int col = 0; col < 7; ++col) {
    gfx->drawStr(25 + col * (landscape ? 52 : 37), landscape ? 82 : 158, days[(col + 1) % 7]);
  }
  struct tm first = today; first.tm_mday = 1; first.tm_hour = 12;
  mktime(&first);
  int start = (first.tm_wday + 6) % 7;
  int year = today.tm_year + 1900;
  int lengths[] = {31, 28 + ((year % 4 == 0 && year % 100 != 0) || year % 400 == 0), 31,30,31,30,31,31,30,31,30,31};
  for (int day = 1; day <= lengths[today.tm_mon]; ++day) {
    int cell = start + day - 1, x = 26 + (cell % 7) * (landscape ? 52 : 37), y = (landscape ? 112 : 188) + (cell / 7) * (landscape ? 26 : 28);
    snprintf(text, sizeof(text), "%2d", day);
    if (day == today.tm_mday) gfx->drawRFrame(x - 4, y - 17, 29, 24, 4);
    gfx->drawStr(x, y, text);
  }
  gfx->drawHLine(20, height - 40, width - 40);
  gfx->drawStr(20, height - 16, "Offline - connect PC to sync plans");
  sendThemedBuffer();
}

void setup() {
  Serial.begin(115200); delay(300);
  Serial.println("CalendarPet firmware 0.6.0");
  frameLock = xSemaphoreCreateMutex();
  setenv("TZ", "CST-8", 1); tzset();
  Wire.begin(13, 14); Wire.setTimeOut(100);
  bool rtcOK = rtcRead();
  lcd.begin(0, U8G2_R0); gfx = lcd.getU8g2();
  analogReadResolution(12); analogSetAttenuation(ADC_6db); delay(20);
  esp_err_t cacheInit = nvs_flash_init_partition("calcache");
  if (cacheInit == ESP_ERR_NVS_NO_FREE_PAGES || cacheInit == ESP_ERR_NVS_NEW_VERSION_FOUND) {
    nvs_flash_erase_partition("calcache");
    cacheInit = nvs_flash_init_partition("calcache");
  }
  if (cacheInit != ESP_OK || !prefs.begin("calendarpet", false, "calcache")) {
    Serial.printf("CACHE initialization failed: %d\n", int(cacheInit));
  }
  batteryGainPpm = prefs.getUInt("bat_gain", CalendarBattery::DEFAULT_GAIN_PPM);
  if (batteryGainPpm < 900000 || batteryGainPpm > 1100000) batteryGainPpm = CalendarBattery::DEFAULT_GAIN_PPM;
  batteryFullRawMillivolts = prefs.getUInt("bat_full", 0);
  if (batteryFullRawMillivolts < 4050 || batteryFullRawMillivolts > 4250) batteryFullRawMillivolts = 0;
  sampleBattery();
  uint32_t savedCRC = prefs.getUInt("crc", 0);
  displayedRotation = prefs.getUChar("rotation", 0) & 3;
  displayedDark = prefs.getBool("dark", false);
  size_t savedLength = displayedRotation % 2 ? 15000 : FRAME_SIZE;
  if (prefs.getBytesLength("frame") == savedLength) {
    prefs.getBytes("frame", displayedFrame, savedLength);
    if (crc32(displayedFrame, savedLength) == savedCRC) {
      haveFrame = true; lastFrameCRC = savedCRC; drawBitmap(displayedFrame, displayedRotation);
    }
  }
  initCalendarUi();
  if (haveCalendarData) {
    displayedRotation = jsonNumber(calendarData, "rotation"); displayedDark = strcmp(jsonText(calendarData, "theme"), "dark") == 0;
    nativeView = true; redrawNativeView();
  } else if (!haveFrame) { if (rtcOK) drawOfflineCalendar(); else drawWelcome(); }
  BLEDevice::init("CalendarPet-S3");
  BLEDevice::setMTU(185);
  auto security = new BLESecurity();
  security->setAuthenticationMode(ESP_LE_AUTH_BOND);
  security->setCapability(ESP_IO_CAP_NONE);
  security->setInitEncryptionKey(ESP_BLE_ENC_KEY_MASK | ESP_BLE_ID_KEY_MASK);
  auto server = BLEDevice::createServer(); server->setCallbacks(new ServerCallbacks());
  auto service = server->createService(SERVICE_UUID);
  auto rx = service->createCharacteristic(WRITE_UUID, BLECharacteristic::PROPERTY_WRITE);
  rx->setAccessPermissions(ESP_GATT_PERM_WRITE_ENCRYPTED);
  rx->setCallbacks(new RxCallbacks());
  statusChar = service->createCharacteristic(STATUS_UUID, BLECharacteristic::PROPERTY_READ | BLECharacteristic::PROPERTY_NOTIFY);
  statusChar->setAccessPermissions(ESP_GATT_PERM_READ_ENCRYPTED);
  statusChar->addDescriptor(new BLE2902());
  actionsChar = service->createCharacteristic(ACTIONS_UUID, BLECharacteristic::PROPERTY_READ);
  actionsChar->setAccessPermissions(ESP_GATT_PERM_READ_ENCRYPTED);
  updateActionCharacteristic();
  report(0, 0);
  service->start();
  auto advertising = BLEDevice::getAdvertising();
  advertising->addServiceUUID(SERVICE_UUID);
  advertising->setScanResponse(true);
  BLEDevice::startAdvertising();
  Serial.printf("READY name=CalendarPet-S3 size=300x400 rtc=%d\n", rtcOK);
}

void loop() {
  if (Serial.available()) {
    char command = Serial.read();
    static bool collectingCalibration = false;
    static uint32_t calibrationStarted = 0;
    static String calibrationText;
    static char calibrationKind = 'c';
    if (collectingCalibration && millis() - calibrationStarted > 2000) { collectingCalibration = false; calibrationText = ""; }
    if (collectingCalibration) {
      if (command == '\n') {
        if (calibrationText.length()) {
          if (calibrationKind == 'f') learnBatteryFull(calibrationText.toInt());
          else calibrateBattery(calibrationText.toInt());
        }
        collectingCalibration = false; calibrationText = "";
      } else if (command >= '0' && command <= '9' && calibrationText.length() < 4) calibrationText += command;
      else { collectingCalibration = false; calibrationText = ""; Serial.println("CALPET_CAL ok=0 reason=invalid_command"); }
      command = 0;
    } else if (command == 'c' || command == 'f') {
      collectingCalibration = true; calibrationKind = command; calibrationStarted = millis(); calibrationText = ""; command = 0;
    }
    if (command == '?') {
      time_t stamp = time(nullptr);
      Serial.printf("CALPET_STATUS connected=%d receiving=%d displayed=%d id=%lu crc=%08lx epoch=%lu psram=%u rotation=%u\n",
                    bleConnected, receiving, haveFrame, (unsigned long)frameId,
                    (unsigned long)lastFrameCRC, (unsigned long)stamp, ESP.getPsramSize(), displayedRotation);
      int year, month; monthParts(year, month);
      Serial.printf("CALPET_UI view=%s offset=%d year=%d month=%d selected=%d total=%d pending=%d native=%d boot=%d key=%d id=%s\n",
                    reminderView ? "reminders" : "calendar", monthOffset, year, month + 1, selectedReminder,
                    reminderCount(), cJSON_GetArraySize(deleteQueue), nativeView, digitalRead(CALENDAR_BOOT_GPIO), digitalRead(CALENDAR_KEY_GPIO),
                    reminderCount() ? jsonText(cJSON_GetArrayItem(eventArray(), min(selectedReminder, reminderCount() - 1)), "id") : "none");
      Serial.printf("CALPET_POWER mv=%d percent=%d theme=%s header_minute=%lu header_connected=%d\n",
                    batteryMillivolts, batteryPercent, displayedDark ? "dark" : "light", (unsigned long)headerMinute, headerConnected);
      Serial.printf("CALPET_BATTERY raw_mv=%d filtered_mv=%d percent=%d target=%d gain_ppm=%d samples=%u spread_mv=%d invalid=%u adc_db=6 full_raw_mv=%d effective_full_mv=%d\n",
        batteryMeasurement.rawMillivolts, batteryMillivolts, batteryPercent, batteryGauge.targetPercent,
        batteryGainPpm, batteryMeasurement.validSamples, batteryMeasurement.spreadMillivolts, batteryGauge.invalidBatches,
        batteryFullRawMillivolts, CalendarBattery::effectiveFullMillivolts(batteryFullRawMillivolts, batteryGainPpm));
      struct tm selected; localtime_r(&selectedDay, &selected);
      Serial.printf("CALPET_VIEW mode=%s date=%04d-%02d-%02d confirm=%d target=%s scope=%s count=%d first=%lu first_id=%s font=16 footer_lines=1\n",
                    dayView ? "day" : "month", selected.tm_year + 1900, selected.tm_mon + 1, selected.tm_mday, confirmDelete,
                    confirmDelete ? deleteTargetId.c_str() : "none", agendaScope.c_str(), visibleAgendaCount,
                    (unsigned long)firstAgendaStamp, firstAgendaId.c_str());
      Serial.printf("CALPET_LAYOUT divider=%d weeks=%d title_base=58 weekday_base=86 first_base=%d last_base=%d bottom_gap=%d pages=%u page=%u hold_ms=%lu source_bytes=%u rendered_bytes=%u\n",
                    CALENDAR_DIVIDER_X, calendarWeeks, calendarFirstBaseline, calendarLastBaseline,
                    (displayedRotation % 2 ? 300 : 400) - 25 - (calendarLastBaseline + 6),
                    unsigned(agendaPages.size()), agendaPages.empty() ? 0 : unsigned(agendaPageIndex + 1),
                    (unsigned long)agendaPageDuration(), unsigned(agendaSourceBytes), unsigned(agendaRenderedBytes));
    } else if (command == 'V') batteryDiagnostics();
    else if (command == 'b') uiButton(true, ButtonEvent::Short);
    else if (command == 'k') uiButton(false, ButtonEvent::Short);
    else if (command == 'B') uiButton(true, ButtonEvent::Long);
    else if (command == 'K') uiButton(false, ButtonEvent::Long);
    else if (command == 'T') buttonSelfTest();
    else if (command == 'G') calendarLogicSelfTest();
    else if (command == 'W') agendaWrapSelfTest();
    else if (command == '>') { if (!reminderView) { advanceAgendaPage(); redrawNativeView(); } }
    else if (command == 'P') {
      cJSON *root = cJSON_CreateObject(), *lines = cJSON_CreateArray();
      cJSON_AddNumberToObject(root, "page", agendaPages.empty() ? 0 : agendaPageIndex + 1);
      cJSON_AddNumberToObject(root, "pages", agendaPages.size()); cJSON_AddItemToObject(root, "lines", lines);
      if (!agendaPages.empty()) for (const auto &line : agendaPages[agendaPageIndex].lines) cJSON_AddItemToArray(lines, cJSON_CreateString(line.text.c_str()));
      char *raw = cJSON_PrintUnformatted(root); Serial.printf("CALPET_PAGE %s\n", raw ? raw : "{}");
      if (raw) cJSON_free(raw); cJSON_Delete(root);
    }
    else if (command == 'D') {
      uint8_t *buffer = gfx->getBufferPtr();
      Serial.printf("CALPET_BUFFER bytes=15200 rotation=%u crc=%08lx\n", displayedRotation, (unsigned long)crc32(buffer, 15200));
      Serial.write(buffer, 15200); Serial.write('\n');
    }
  }
  if (restartAdvertising) {
    restartAdvertising = false; delay(200); BLEDevice::startAdvertising();
  }
  if (xSemaphoreTake(frameLock, pdMS_TO_TICKS(20)) == pdTRUE) {
    processCalendarData();
    if (receiving && millis() - lastDataMillis > 15000) {
      receiving = false; report(132, frameId);
    }
    if (pendingFrame) {
      memcpy(displayedFrame, incomingFrame, frameLength);
      displayedRotation = incomingRotation; displayedDark = incomingDark;
      if (!nativeView || !haveCalendarData) drawBitmap(displayedFrame, incomingRotation);
      if (syncedEpoch) rtcSet(uint32_t(time(nullptr)));
      if (persistFrame && (expectedCRC != prefs.getUInt("crc", 0) || prefs.getUChar("rotation", 255) != incomingRotation || prefs.getBool("dark", false) != incomingDark)) {
        size_t saved = prefs.putBytes("frame", displayedFrame, frameLength);
        if (saved == frameLength) {
          prefs.putUInt("crc", expectedCRC);
          prefs.putUInt("epoch", syncedEpoch);
          prefs.putUChar("rotation", incomingRotation);
          prefs.putBool("dark", incomingDark);
        }
        Serial.printf("CACHE saved=%u requested=%u rotation=%u\n", unsigned(saved), unsigned(frameLength), incomingRotation);
      }
      displayedRotation = incomingRotation;
      if (nativeView && haveCalendarData) redrawNativeView();
      lastFrameCRC = expectedCRC; haveFrame = true; pendingFrame = false;
      report(2, frameId, expectedCRC);
      Serial.printf("DISPLAYED id=%lu crc=%08lx bytes=%u\n", (unsigned long)frameId, (unsigned long)expectedCRC, unsigned(frameLength));
    }
    xSemaphoreGive(frameLock);
  }
  tickCalendarUi();
  tickStatusHeader();
  // Keep the encrypted read-only telemetry current without sending notifications.
  static uint32_t lastTelemetry = 0;
  if (millis() - lastTelemetry >= 10000) {
    lastTelemetry = millis();
    if (xSemaphoreTake(frameLock, pdMS_TO_TICKS(20)) == pdTRUE) {
      uint8_t reply[13] = {statusCode};
      for (int i = 0; i < 4; ++i) { reply[i + 1] = (statusId >> (i * 8)) & 255; reply[i + 5] = (statusCRC >> (i * 8)) & 255; }
      reply[9] = batteryMillivolts & 255; reply[10] = (batteryMillivolts >> 8) & 255;
      reply[11] = batteryPercent < 0 ? 255 : batteryPercent; reply[12] = bleConnected;
      statusChar->setValue(reply, sizeof(reply)); xSemaphoreGive(frameLock);
    }
  }
  // Keep an offline date calendar after the cached snapshot's date expires.
  static uint32_t lastOfflineCheck = 0;
  if (!bleConnected && millis() - lastOfflineCheck > 60000) {
    lastOfflineCheck = millis();
    uint32_t snapshotEpoch = prefs.getUInt("epoch", 0);
    time_t stamp = time(nullptr);
    if (stamp > 1735689600 && (!haveFrame || (stamp + 28800) / 86400 != (snapshotEpoch + 28800) / 86400)) {
      if (haveCalendarData) { nativeView = true; redrawNativeView(); }
      else drawOfflineCalendar();
    }
  }
  delay(10);
}
