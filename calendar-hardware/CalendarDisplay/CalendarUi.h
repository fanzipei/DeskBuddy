#pragma once

#include <cJSON.h>
#include <esp_heap_caps.h>

constexpr size_t MAX_CALENDAR_DATA = 128 * 1024;
constexpr int CALENDAR_BOOT_GPIO = 0;
constexpr int CALENDAR_KEY_GPIO = 18;
constexpr char ACTIONS_UUID[] = "9a5e0004-24dc-4d20-8aa1-65e6b402c73d";

void applyRotation(uint8_t rotation);
Preferences dataPrefs;
BLECharacteristic *actionsChar = nullptr;
cJSON *calendarData = nullptr, *deleteQueue = nullptr;
bool haveCalendarData = false, nativeView = false, reminderView = false;
bool dayView = false;
time_t selectedDay = 0;
int monthOffset = 0, selectedReminder = 0;
String uiNotice;
uint32_t noticeUntil = 0;
uint8_t *metadataBuffer = nullptr;
size_t metadataLength = 0, metadataReceived = 0;
uint32_t metadataId = 0, metadataCRC = 0, metadataLastMillis = 0;
bool metadataReceiving = false, metadataPending = false, deleteAckPending = false;
char deleteAckToken[17] = {};

enum class ButtonEvent { None, Short, Long };
struct DebouncedButton {
  bool raw = false, stable = false, armed = true, longSent = false;
  uint32_t changed = 0, pressedAt = 0;
  void begin(bool pressed, uint32_t stamp) {
    raw = stable = pressed; armed = !pressed; longSent = false; changed = pressedAt = stamp;
  }
  ButtonEvent tick(bool pressed, uint32_t stamp) {
    if (pressed != raw) { raw = pressed; changed = stamp; }
    if (raw != stable && uint32_t(stamp - changed) >= 35) {
      stable = raw;
      if (stable) { pressedAt = stamp; longSent = false; }
      else {
        bool wasArmed = armed; armed = true;
        if (wasArmed && !longSent) return ButtonEvent::Short;
      }
    }
    if (stable && armed && !longSent && uint32_t(stamp - pressedAt) >= 900) {
      longSent = true; return ButtonEvent::Long;
    }
    return ButtonEvent::None;
  }
};
DebouncedButton bootButton, keyButton;

void *uiMalloc(size_t size) {
  void *result = heap_caps_malloc(size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  return result ? result : malloc(size);
}
const char *jsonText(cJSON *object, const char *key) {
  cJSON *item = cJSON_GetObjectItemCaseSensitive(object, key);
  return cJSON_IsString(item) && item->valuestring ? item->valuestring : "";
}
int64_t jsonNumber(cJSON *object, const char *key) {
  cJSON *item = cJSON_GetObjectItemCaseSensitive(object, key);
  return cJSON_IsNumber(item) ? int64_t(item->valuedouble) : 0;
}
bool validHex(const char *text, size_t length) {
  if (strlen(text) != length) return false;
  for (size_t i = 0; i < length; ++i) if (!strchr("0123456789abcdef", text[i])) return false;
  return true;
}
cJSON *eventArray() { return calendarData ? cJSON_GetObjectItemCaseSensitive(calendarData, "events") : nullptr; }
int reminderCount() { return cJSON_GetArraySize(eventArray()); }
bool saveJson(const char *key, cJSON *value) {
  char *raw = cJSON_PrintUnformatted(value);
  if (!raw) return false;
  size_t length = strlen(raw);
  bool success = dataPrefs.putBytes(key, raw, length) == length;
  cJSON_free(raw);
  return success;
}
cJSON *loadJson(const char *key) {
  size_t length = dataPrefs.getBytesLength(key);
  if (!length || length > MAX_CALENDAR_DATA) return nullptr;
  char *raw = static_cast<char *>(uiMalloc(length + 1));
  if (!raw) return nullptr;
  dataPrefs.getBytes(key, raw, length); raw[length] = 0;
  cJSON *result = cJSON_ParseWithLength(raw, length + 1);
  free(raw); return result;
}
bool hiddenByDelete(cJSON *event) {
  cJSON *action;
  cJSON_ArrayForEach(action, deleteQueue) {
    if (strcmp(jsonText(action, "id"), jsonText(event, "id")) == 0) return true;
  }
  return false;
}
void filterDeleted(cJSON *root) {
  cJSON *events = cJSON_GetObjectItemCaseSensitive(root, "events");
  for (int i = cJSON_GetArraySize(events) - 1; i >= 0; --i) {
    if (hiddenByDelete(cJSON_GetArrayItem(events, i))) cJSON_DeleteItemFromArray(events, i);
  }
}
void updateActionCharacteristic() {
  if (!actionsChar) return;
  cJSON *first = cJSON_GetArrayItem(deleteQueue, 0);
  char *raw = first ? cJSON_PrintUnformatted(first) : nullptr;
  actionsChar->setValue(raw ? raw : "{}");
  if (raw) cJSON_free(raw);
}
bool validCalendar(cJSON *root) {
  if (!cJSON_IsObject(root) || jsonNumber(root, "v") != 1) return false;
  int rotation = jsonNumber(root, "rotation");
  cJSON *events = cJSON_GetObjectItemCaseSensitive(root, "events");
  if (rotation < 0 || rotation > 3 || !cJSON_IsArray(events)) return false;
  cJSON *event;
  cJSON_ArrayForEach(event, events) {
    int repeat = jsonNumber(event, "r");
    if (!validHex(jsonText(event, "id"), 32) || !*jsonText(event, "title") || strlen(jsonText(event, "title")) > 1000
        || jsonNumber(event, "s") < 0 || repeat < 0 || repeat > 3) return false;
  }
  return true;
}
void fitText(int x, int y, const char *text, int width) {
  String out;
  const char *cursor = text;
  while (*cursor) {
    uint8_t first = uint8_t(*cursor);
    int bytes = first < 128 ? 1 : (first & 0xe0) == 0xc0 ? 2 : (first & 0xf0) == 0xe0 ? 3 : 4;
    char character[5] = {};
    int count = 0;
    while (count < bytes && cursor[count]) { character[count] = cursor[count]; ++count; }
    String candidate = out + character;
    if (gfx->getUTF8Width(candidate.c_str()) > width - 10) { out += ".."; break; }
    out = candidate; cursor += count;
  }
  gfx->drawUTF8(x, y, out.c_str());
}
bool eventAllDay(cJSON *event) { return cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(event, "a")); }
bool eventHasTime(cJSON *event) {
  if (eventAllDay(event)) return false;
  cJSON *explicitTime = cJSON_GetObjectItemCaseSensitive(event, "t");
  if (cJSON_IsBool(explicitTime)) return cJSON_IsTrue(explicitTime);
  time_t stamp = jsonNumber(event, "s"); struct tm at; localtime_r(&stamp, &at);
  return at.tm_hour || at.tm_min || at.tm_sec;
}
int64_t localDay(int64_t epoch) { return (epoch + 28800) / 86400; }
bool occursOn(cJSON *event, time_t noon) {
  int64_t start = jsonNumber(event, "s"), end = jsonNumber(event, "e"), until = jsonNumber(event, "u");
  int64_t day = localDay(noon), origin = localDay(start);
  if (day < origin || (until && day > localDay(until))) return false;
  int repeat = jsonNumber(event, "r");
  if (!repeat) return day >= origin && day <= (end > start ? localDay(end - 1) : origin);
  if (repeat == 1) return true;
  if (repeat == 2) return (day - origin) % 7 == 0;
  time_t originalStamp = start;
  struct tm original, target;
  localtime_r(&originalStamp, &original); localtime_r(&noon, &target);
  return original.tm_mday == target.tm_mday;
}
void monthParts(int &year, int &month) {
  if (dayView && selectedDay) {
    struct tm selected; localtime_r(&selectedDay, &selected);
    year = selected.tm_year + 1900; month = selected.tm_mon; return;
  }
  time_t stamp = time(nullptr); struct tm today; localtime_r(&stamp, &today);
  int index = (today.tm_year + 1900) * 12 + today.tm_mon + monthOffset;
  year = index / 12; month = index % 12;
}
int monthDays(int year, int month) {
  int lengths[] = {31,28,31,30,31,30,31,31,30,31,30,31};
  return month == 1 ? 28 + (year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)) : lengths[month];
}
#include "CalendarView.h"

void redrawNativeView() { if (reminderView) drawReminderList(); else drawDeviceCalendar(); }
void showNotice(const char *message) { uiNotice = message; noticeUntil = millis() + 2200; }
void deleteSelectedReminder() {
  int count = reminderCount();
  if (!count) return;
  cJSON *event = cJSON_GetArrayItem(eventArray(), selectedReminder);
  cJSON *action = cJSON_CreateObject();
  char token[17]; snprintf(token, sizeof(token), "%08lx%08lx", (unsigned long)esp_random(), (unsigned long)esp_random());
  cJSON_AddStringToObject(action, "a", token); cJSON_AddStringToObject(action, "id", jsonText(event, "id"));
  cJSON_AddItemToArray(deleteQueue, action);
  // Durable intent first; a power loss must never resurrect a local deletion.
  if (!saveJson("deletes", deleteQueue)) {
    cJSON_DeleteItemFromArray(deleteQueue, cJSON_GetArraySize(deleteQueue) - 1);
    showNotice("删除失败：存储空间不足"); return;
  }
  cJSON_DeleteItemFromArray(eventArray(), selectedReminder);
  saveJson("dataset", calendarData); dataPrefs.putUInt("sourcecrc", 0);
  selectedReminder = max(0, min(selectedReminder, reminderCount() - 1));
  updateActionCharacteristic(); showNotice(bleConnected ? "已删除，待PC同步" : "已删除，待重连同步");
  Serial.printf("UI_DELETE action=%s remaining=%d\n", token, reminderCount());
}
void uiButton(bool boot, ButtonEvent event) {
  if (event == ButtonEvent::None) return;
  lastInteractionMillis = millis();
  resetAgendaReading();
  nativeView = true;
  if (confirmDelete) {
    if (event != ButtonEvent::Short) return;
    confirmDelete = false;
    if (!boot) {
      bool found = false;
      for (int i = 0; i < reminderCount(); ++i) {
        if (deleteTargetId == jsonText(cJSON_GetArrayItem(eventArray(), i), "id")) { selectedReminder = i; found = true; break; }
      }
      if (found) deleteSelectedReminder(); else showNotice("提醒已移除");
    }
    deleteTargetId = ""; redrawNativeView(); return;
  }
  if (event == ButtonEvent::Long) {
    if (reminderView) {
      if (!boot) { reminderView = false; uiNotice = ""; }
      else if (reminderCount()) {
        cJSON *target = cJSON_GetArrayItem(eventArray(), selectedReminder);
        deleteTargetId = jsonText(target, "id"); deleteTargetTitle = jsonText(target, "title");
        deleteTargetRepeats = jsonNumber(target, "r") != 0; confirmDelete = true;
      }
    } else if (boot) { reminderView = true; uiNotice = ""; }
    else { ensureSelectedDay(); dayView = !dayView; }
  } else if (reminderView) {
    selectedReminder = constrain(selectedReminder + (boot ? 1 : -1), 0, max(0, reminderCount() - 1));
    uiNotice = "";
  } else {
    moveCalendar(boot);
  }
  redrawNativeView();
}
void initCalendarUi() {
  cJSON_Hooks hooks = {uiMalloc, free}; cJSON_InitHooks(&hooks);
  esp_err_t init = nvs_flash_init_partition("caldata");
  if (init == ESP_ERR_NVS_NO_FREE_PAGES || init == ESP_ERR_NVS_NEW_VERSION_FOUND) {
    nvs_flash_erase_partition("caldata"); init = nvs_flash_init_partition("caldata");
  }
  if (init != ESP_OK || !dataPrefs.begin("calendarui", false, "caldata")) Serial.println("CALDATA init failed");
  deleteQueue = loadJson("deletes");
  if (!cJSON_IsArray(deleteQueue)) { cJSON_Delete(deleteQueue); deleteQueue = cJSON_CreateArray(); }
  calendarData = loadJson("dataset");
  if (validCalendar(calendarData)) { filterDeleted(calendarData); haveCalendarData = true; }
  else { cJSON_Delete(calendarData); calendarData = nullptr; }
  metadataBuffer = static_cast<uint8_t *>(uiMalloc(MAX_CALENDAR_DATA + 1));
  calendarHome(); lastInteractionMillis = millis();
  pinMode(CALENDAR_BOOT_GPIO, INPUT_PULLUP); pinMode(CALENDAR_KEY_GPIO, INPUT_PULLUP);
  bootButton.begin(digitalRead(CALENDAR_BOOT_GPIO) == LOW, millis()); keyButton.begin(digitalRead(CALENDAR_KEY_GPIO) == LOW, millis());
}
void processCalendarData() {
  if (metadataPending) {
    metadataPending = false; metadataBuffer[metadataLength] = 0;
    cJSON *next = cJSON_ParseWithLength(reinterpret_cast<char *>(metadataBuffer), metadataLength + 1);
    if (!validCalendar(next)) { cJSON_Delete(next); report(137, metadataId); return; }
    String selectedId = reminderCount() ? jsonText(cJSON_GetArrayItem(eventArray(), selectedReminder), "id") : "";
    filterDeleted(next);
    bool hasPendingDeletes = cJSON_GetArraySize(deleteQueue) != 0;
    if (hasPendingDeletes || dataPrefs.getUInt("sourcecrc", 0) != metadataCRC) {
      if (!saveJson("dataset", next)) { cJSON_Delete(next); report(138, metadataId); return; }
      // A filtered snapshot differs from its source. Do not let a later Undo
      // with the same source CRC skip writing the restored items to flash.
      dataPrefs.putUInt("sourcecrc", hasPendingDeletes ? 0 : metadataCRC);
    }
    cJSON_Delete(calendarData); calendarData = next; haveCalendarData = true;
    displayedRotation = jsonNumber(calendarData, "rotation");
    bool newDark = strcmp(jsonText(calendarData, "theme"), "dark") == 0;
    nativeView = true;
    displayedDark = newDark;
    for (int i = 0; i < reminderCount(); ++i) {
      if (selectedId == jsonText(cJSON_GetArrayItem(eventArray(), i), "id")) { selectedReminder = i; break; }
    }
    selectedReminder = constrain(selectedReminder, 0, max(0, reminderCount() - 1));
    if (confirmDelete) {
      bool targetExists = false;
      for (int i = 0; i < reminderCount(); ++i) if (deleteTargetId == jsonText(cJSON_GetArrayItem(eventArray(), i), "id")) targetExists = true;
      if (!targetExists) { confirmDelete = false; deleteTargetId = ""; showNotice("提醒已移除"); }
    }
    if (nativeView || !haveFrame) redrawNativeView();
    report(4, metadataId, metadataCRC);
    Serial.printf("DATASET events=%d pending_deletes=%d\n", reminderCount(), cJSON_GetArraySize(deleteQueue));
  }
  if (deleteAckPending) {
    deleteAckPending = false;
    for (int i = 0; i < cJSON_GetArraySize(deleteQueue); ++i) {
      if (strcmp(jsonText(cJSON_GetArrayItem(deleteQueue, i), "a"), deleteAckToken) == 0) {
        if (!saveJson("dataset", calendarData)) break;
        cJSON *action = cJSON_DetachItemFromArray(deleteQueue, i);
        if (saveJson("deletes", deleteQueue)) cJSON_Delete(action);
        else cJSON_InsertItemInArray(deleteQueue, i, action);
        break;
      }
    }
    updateActionCharacteristic();
  }
  if (metadataReceiving && millis() - metadataLastMillis > 15000) {
    metadataReceiving = false; report(139, metadataId);
  }
}
void tickCalendarUi() {
  uint32_t stamp = millis();
  bool boot = digitalRead(CALENDAR_BOOT_GPIO) == LOW, key = digitalRead(CALENDAR_KEY_GPIO) == LOW;
  if (boot || key) lastInteractionMillis = stamp;
  if (boot && key) { bootButton.begin(true, stamp); keyButton.begin(true, stamp); return; }
  uiButton(true, bootButton.tick(boot, stamp)); uiButton(false, keyButton.tick(key, stamp));
  if (uiNotice.length() && int32_t(stamp - noticeUntil) >= 0) { uiNotice = ""; if (nativeView) redrawNativeView(); }
  if (!reminderView && !boot && !key && uint32_t(stamp - lastInteractionMillis) >= CALENDAR_IDLE_MS
      && (dayView || monthOffset || localDay(selectedDay) != localDay(time(nullptr)))) {
    calendarHome(); nativeView = true; redrawNativeView(); Serial.println("UI_IDLE_HOME");
  }
  if (!reminderView && nativeView && !boot && !key && agendaPages.size() > 1
      && uint32_t(stamp - agendaPageSince) >= agendaPageDuration()) {
    advanceAgendaPage(); redrawNativeView();
  }
  // Update offline recent entries too; a body expiry must not wait for PC sync.
  static time_t checkedSecond = 0;
  time_t clock = time(nullptr);
  if (!reminderView && nativeView && haveCalendarData && !dayView && !monthOffset && clock != checkedSecond) {
    checkedSecond = clock;
    auto upcoming = collectAgenda(clock);
    String signature;
    for (const auto &entry : upcoming) signature += String(jsonText(entry.event, "id")) + "/" + String(int64_t(entry.stamp)) + "|";
    static String previousSignature;
    if (signature != previousSignature) { previousSignature = signature; redrawNativeView(); }
  }
}
void buttonSelfTest() {
  DebouncedButton button; button.begin(false, 0); bool pass = true;
  pass &= button.tick(true, 10) == ButtonEvent::None;
  pass &= button.tick(false, 20) == ButtonEvent::None;
  pass &= button.tick(true, 25) == ButtonEvent::None;
  pass &= button.tick(true, 60) == ButtonEvent::None;
  pass &= button.tick(false, 200) == ButtonEvent::None;
  pass &= button.tick(false, 235) == ButtonEvent::Short;
  button.begin(false, 300);
  button.tick(true, 310); button.tick(true, 345);
  pass &= button.tick(true, 1244) == ButtonEvent::None;
  pass &= button.tick(true, 1245) == ButtonEvent::Long;
  pass &= button.tick(true, 2000) == ButtonEvent::None;
  button.tick(false, 2010); pass &= button.tick(false, 2045) == ButtonEvent::None;
  button.begin(true, 3000); button.tick(false, 3100); pass &= button.tick(false, 3135) == ButtonEvent::None;
  Serial.printf("BUTTON_SELFTEST %s\n", pass ? "PASS" : "FAIL");
}
