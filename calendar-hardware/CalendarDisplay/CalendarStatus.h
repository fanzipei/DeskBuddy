#pragma once
#include "BatteryGauge.h"

// GPIO4 ADC1_CH3 and 3x divider follow Waveshare's 03_ADC_Test example.
int batteryMillivolts = 0, batteryPercent = -1;
CalendarBattery::Gauge batteryGauge;
CalendarBattery::Measurement batteryMeasurement;
int batteryGainPpm = CalendarBattery::DEFAULT_GAIN_PPM;
int batteryFullRawMillivolts = 0;
bool displayedDark = false, incomingDark = false;
uint32_t headerMinute = 0xffffffff, batterySampleMillis = 0;
bool headerConnected = false;
int headerBattery = -2;

CalendarBattery::Measurement measureBattery() {
  uint16_t readings[CalendarBattery::SAMPLE_COUNT];
  // Arduino 3.3.12 creates the eFuse calibration handle from the *global*
  // attenuation. Set it before first conversion; changing only the pin would
  // leave the calibration configured for the wrong input range.
  analogReadMilliVolts(4); delay(2);
  for (size_t i = 0; i < CalendarBattery::SAMPLE_COUNT; ++i) {
    readings[i] = uint16_t(analogReadMilliVolts(4)); delay(1);
  }
  return CalendarBattery::reduceSamples(readings, CalendarBattery::SAMPLE_COUNT);
}

void sampleBattery() {
  batteryMeasurement = measureBattery();
  batteryGauge.update(batteryMeasurement, batteryGainPpm, batteryFullRawMillivolts);
  batteryMillivolts = batteryGauge.millivolts;
  batteryPercent = batteryGauge.percent;
  batterySampleMillis = millis();
}

void batteryDiagnostics() {
  // Read-only comparison, preserving the gauge and restoring the normal range.
  analogSetAttenuation(ADC_11db); delay(10);
  auto highRange = measureBattery();
  analogSetAttenuation(ADC_6db); delay(10);
  auto lowRange = measureBattery();
  Serial.printf("CALPET_ADC a6_mv=%d a12_mv=%d a6_spread=%d a12_spread=%d valid6=%d valid12=%d\n",
    lowRange.rawMillivolts, highRange.rawMillivolts, lowRange.spreadMillivolts,
    highRange.spreadMillivolts, lowRange.valid, highRange.valid);
}

void calibrateBattery(int referenceMillivolts) {
  auto sample = measureBattery();
  int gain = referenceMillivolts == 0 ? CalendarBattery::DEFAULT_GAIN_PPM :
    (sample.valid ? CalendarBattery::calibrationForReference(referenceMillivolts, sample.rawMillivolts) : 0);
  if (!gain || prefs.putUInt("bat_gain", gain) != sizeof(uint32_t)) {
    Serial.println("CALPET_CAL ok=0 reason=invalid_reference_or_storage"); return;
  }
  batteryGainPpm = gain; batteryGauge.reset(); sampleBattery();
  Serial.printf("CALPET_CAL ok=1 gain_ppm=%d raw_mv=%d mv=%d percent=%d\n",
    batteryGainPpm, batteryMeasurement.rawMillivolts, batteryMillivolts, batteryPercent);
}

void learnBatteryFull(int rawReferenceMillivolts) {
  // The PC tool requires an explicit user-confirmed full charge and samples a
  // stable minute. Voltage alone never automatically declares charge complete.
  auto sample = measureBattery();
  if ((rawReferenceMillivolts != 0 &&
      (rawReferenceMillivolts < 4050 || rawReferenceMillivolts > 4250 || !sample.valid ||
       abs(sample.rawMillivolts - rawReferenceMillivolts) > 15)) ||
      prefs.putUInt("bat_full", rawReferenceMillivolts) != sizeof(uint32_t)) {
    Serial.println("CALPET_FULL ok=0 reason=invalid_or_unstable_reference"); return;
  }
  batteryFullRawMillivolts = rawReferenceMillivolts; batteryGauge.reset(); sampleBattery();
  Serial.printf("CALPET_FULL ok=1 full_raw_mv=%d effective_full_mv=%d mv=%d percent=%d\n",
    batteryFullRawMillivolts, CalendarBattery::effectiveFullMillivolts(batteryFullRawMillivolts, batteryGainPpm),
    batteryMillivolts, batteryPercent);
}

void drawStatusHeader() {
  int width = displayedRotation % 2 ? 400 : 300;
  gfx->setDrawColor(displayedDark ? 1 : 0); gfx->drawBox(0, 0, width, 25);
  gfx->setDrawColor(displayedDark ? 0 : 1);
  time_t stamp = time(nullptr); struct tm at; localtime_r(&stamp, &at);
  char text[32]; snprintf(text, sizeof(text), "%02d:%02d", at.tm_hour, at.tm_min);
  gfx->setFont(u8g2_font_helvB14_tf); gfx->drawStr(13, 19, stamp > 1735689600 ? text : "--:--");
  gfx->setFont(u8g2_font_6x12_tf);
  snprintf(text, sizeof(text), "%04d/%02d/%02d", at.tm_year + 1900, at.tm_mon + 1, at.tm_mday);
  if (stamp > 1735689600) gfx->drawStr(width / 2 - 37, 17, text);
  int x = width - 105;
  gfx->drawLine(x + 6, 4, x + 6, 22);
  gfx->drawLine(x + 6, 4, x + 13, 10); gfx->drawLine(x + 13, 10, x, 19);
  gfx->drawLine(x + 6, 22, x + 13, 16); gfx->drawLine(x + 13, 16, x, 7);
  if (!bleConnected) gfx->drawLine(x - 3, 22, x + 16, 3);
  else gfx->drawDisc(x + 20, 13, 2);
  x = width - 68;
  gfx->drawRFrame(x, 7, 28, 13, 2); gfx->drawBox(x + 28, 11, 3, 5);
  if (batteryPercent >= 0) {
    int fill = (batteryPercent * 22 + 99) / 100;
    if (fill) gfx->drawBox(x + 3, 10, fill, 7);
    snprintf(text, sizeof(text), "%d%%", batteryPercent);
  } else snprintf(text, sizeof(text), "?");
  gfx->drawStr(x + 35, 17, text);
  gfx->drawHLine(12, 24, width - 24);
  headerMinute = uint32_t(stamp / 60); headerConnected = bleConnected; headerBattery = batteryPercent;
}

void sendThemedBuffer() {
  if (displayedDark) {
    uint8_t *buffer = gfx->getBufferPtr();
    for (size_t i = 0; i < 15200; ++i) buffer[i] ^= 0xff;
  }
  drawStatusHeader(); gfx->sendBuffer();
}

void tickStatusHeader() {
  if (millis() - batterySampleMillis >= 10000) sampleBattery();
  if (headerMinute != uint32_t(time(nullptr) / 60) || headerConnected != bleConnected || headerBattery != batteryPercent) {
    drawStatusHeader(); gfx->sendBuffer();
  }
}
