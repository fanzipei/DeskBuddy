#pragma once
#include <stdint.h>
#include <stddef.h>

// Voltage-only estimate for a conventional single 4.2V Li-ion/18650 cell.
// This is an engineering default, not a measured characterization of the cell.
// No current, USB-presence or charge-complete signal is available on this board.
namespace CalendarBattery {
constexpr size_t SAMPLE_COUNT = 32;
constexpr int DEFAULT_GAIN_PPM = 1000000;

struct Measurement {
  int rawMillivolts = 0;
  int spreadMillivolts = 0;
  unsigned validSamples = 0;
  bool valid = false;
};

inline Measurement reduceSamples(const uint16_t *adcMillivolts, size_t count) {
  Measurement result;
  uint16_t sorted[SAMPLE_COUNT];
  if (count != SAMPLE_COUNT) return result;
  size_t n = 0;
  for (size_t i = 0; i < count; ++i) {
    // Bad ADC conversions must not be averaged into an artificially low SoC.
    if (adcMillivolts[i] >= 800 && adcMillivolts[i] <= 1500) {
      size_t j = n;
      while (j && sorted[j - 1] > adcMillivolts[i]) { sorted[j] = sorted[j - 1]; --j; }
      sorted[j] = adcMillivolts[i]; ++n;
    }
  }
  result.validSamples = unsigned(n);
  if (n < SAMPLE_COUNT * 3 / 4) return result;
  size_t trim = n / 4;
  uint32_t sum = 0;
  for (size_t i = trim; i < n - trim; ++i) sum += sorted[i];
  size_t kept = n - 2 * trim;
  result.rawMillivolts = int((sum * 3 + kept / 2) / kept); // 200k/100k divider
  result.spreadMillivolts = (sorted[n - trim - 1] - sorted[trim]) * 3;
  result.valid = result.rawMillivolts >= 2500 && result.rawMillivolts <= 4400 && result.spreadMillivolts <= 75;
  return result;
}

inline int calibratedMillivolts(int raw, int gainPpm) {
  if (gainPpm < 900000 || gainPpm > 1100000) gainPpm = DEFAULT_GAIN_PPM;
  return int((int64_t(raw) * gainPpm + 500000) / 1000000);
}

inline int calibrationForReference(int measuredMillivolts, int rawMillivolts) {
  if (measuredMillivolts < 3000 || measuredMillivolts > 4300 || rawMillivolts < 2500) return 0;
  int gain = int((int64_t(measuredMillivolts) * 1000000 + rawMillivolts / 2) / rawMillivolts);
  return gain >= 900000 && gain <= 1100000 ? gain : 0;
}

inline int effectiveFullMillivolts(int fullRawMillivolts, int gainPpm) {
  if (fullRawMillivolts < 4050 || fullRawMillivolts > 4250) return 4180;
  int value = calibratedMillivolts(fullRawMillivolts, gainPpm);
  return value >= 4000 && value <= 4350 ? value : 4180;
}

inline int percentTenths(int millivolts, int fullMillivolts = 4180) {
  // User-confirmed charge completion can anchor the same curve to this board's
  // stable full reading, independently of absolute ADC-voltage calibration.
  if (fullMillivolts >= 4000 && fullMillivolts <= 4350 && fullMillivolts != 4180 && millivolts > 3000)
    millivolts = 3000 + int(int64_t(millivolts - 3000) * 1180 / (fullMillivolts - 3000));
  struct Point { int mv, tenths; };
  static constexpr Point curve[] = {
    {3000, 0}, {3300, 20}, {3500, 50}, {3600, 100}, {3700, 200},
    {3750, 300}, {3800, 400}, {3850, 500}, {3900, 600}, {3950, 700},
    {4000, 800}, {4050, 870}, {4100, 930}, {4150, 980}, {4180, 1000}
  };
  if (millivolts <= curve[0].mv) return 0;
  for (size_t i = 1; i < sizeof(curve) / sizeof(curve[0]); ++i) {
    if (millivolts <= curve[i].mv) {
      const Point &a = curve[i - 1], &b = curve[i];
      return a.tenths + (millivolts - a.mv) * (b.tenths - a.tenths) / (b.mv - a.mv);
    }
  }
  return 1000;
}

class Gauge {
 public:
  int millivolts = 0, percent = -1, targetPercent = -1;
  unsigned invalidBatches = 0;

  void reset() {
    millivolts = 0; percent = targetPercent = -1; invalidBatches = 0;
    voltageQ8 = -1; direction = 0; votes = 0;
  }

  void update(const Measurement &sample, int gainPpm = DEFAULT_GAIN_PPM, int fullRawMillivolts = 0) {
    if (!sample.valid) {
      if (++invalidBatches >= 3) {
        millivolts = 0; percent = targetPercent = -1; voltageQ8 = -1;
        direction = 0; votes = 0;
      }
      return;
    }
    int value = calibratedMillivolts(sample.rawMillivolts, gainPpm);
    if (value < 2500 || value > 4400) { Measurement bad; update(bad, gainPpm, fullRawMillivolts); return; }
    invalidBatches = 0;
    bool first = voltageQ8 < 0;
    if (first) voltageQ8 = value * 256;
    else voltageQ8 += (value * 256 - voltageQ8) / 4;
    millivolts = (voltageQ8 + 128) / 256;
    int tenths = percentTenths(millivolts, effectiveFullMillivolts(fullRawMillivolts, gainPpm));
    targetPercent = (tenths + 5) / 10;
    if (first) { percent = targetPercent; return; }
    // Do not delay a persistently near-empty reading behind a high old value.
    if (millivolts <= 3300) { percent = targetPercent; direction = 0; votes = 0; return; }
    int next = tenths >= percent * 10 + 7 ? 1 : tenths <= percent * 10 - 7 ? -1 : 0;
    if (!next) { direction = 0; votes = 0; return; }
    if (next != direction) { direction = next; votes = 0; }
    if (++votes >= 3) {
      int gap = targetPercent - percent;
      // At most two points per three 10s batches; a brief radio/load spike
      // cannot create a large visible jump, but genuine charging can recover.
      if (gap > 2) gap = 2;
      if (gap < -2) gap = -2;
      percent += gap; votes = 0;
    }
  }

 private:
  int voltageQ8 = -1, direction = 0;
  unsigned votes = 0;
};
} // namespace CalendarBattery
