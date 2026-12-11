#pragma once
#include <vector>
#include <algorithm>

constexpr uint32_t CALENDAR_IDLE_MS = 30000;
bool confirmDelete = false;
String deleteTargetId, deleteTargetTitle;
bool deleteTargetRepeats = false;
uint32_t lastInteractionMillis = 0;
String agendaScope = "recent";
int visibleAgendaCount = 0;
time_t firstAgendaStamp = 0;
String firstAgendaId;
int calendarWeeks = 0, calendarFirstBaseline = 116, calendarLastBaseline = 260;
constexpr int CALENDAR_DIVIDER_X = 222;

time_t localMidnight(time_t stamp) {
  struct tm at; localtime_r(&stamp, &at);
  at.tm_hour = at.tm_min = at.tm_sec = 0;
  return mktime(&at);
}
void calendarHome() {
  dayView = false; monthOffset = 0;
  selectedDay = localMidnight(time(nullptr)) + 43200;
}
void ensureSelectedDay() {
  if (selectedDay < 1735689600) selectedDay = localMidnight(time(nullptr)) + 43200;
}
void selectMonthDay(int year, int month, int day) {
  struct tm at = {};
  at.tm_year = year - 1900; at.tm_mon = month;
  at.tm_mday = constrain(day, 1, monthDays(year, month)); at.tm_hour = 12;
  selectedDay = mktime(&at);
}
void moveCalendar(bool forward) {
  ensureSelectedDay();
  if (dayView) {
    time_t target = selectedDay + (forward ? 86400 : -86400);
    struct tm at, today; time_t stamp = time(nullptr);
    localtime_r(&target, &at); localtime_r(&stamp, &today);
    if (at.tm_year < 70 || at.tm_year >= 200) return;
    selectedDay = target;
    monthOffset = (at.tm_year - today.tm_year) * 12 + at.tm_mon - today.tm_mon;
  } else {
    int year, month; monthParts(year, month);
    int index = year * 12 + month + (forward ? 1 : -1);
    if (index < 1970 * 12 || index >= 2100 * 12) return;
    struct tm selected; localtime_r(&selectedDay, &selected);
    monthOffset += forward ? 1 : -1;
    selectMonthDay(index / 12, index % 12, selected.tm_mday);
  }
}

// Calendar browsing keeps overlapping events; recent view keeps timed entries
// only until 30 minutes after their start, regardless of their end time.
time_t nextOccurrence(cJSON *event, time_t cutoff, time_t afterStart = -1, bool recent = false) {
  int64_t start = jsonNumber(event, "s"), end = jsonNumber(event, "e"), until = jsonNumber(event, "u");
  int64_t duration = end > start ? end - start : !eventHasTime(event) ? 86400 : 0;
  if (recent && eventHasTime(event)) duration = 1800;
  int64_t lower = int64_t(cutoff) - duration + (duration ? 1 : 0);
  lower = max(lower, int64_t(afterStart) + 1);
  int repeat = jsonNumber(event, "r");
  int64_t candidate = start;
  if (!repeat) return start >= lower ? time_t(start) : 0;
  if (repeat == 1 || repeat == 2) {
    int64_t step = repeat == 1 ? 86400 : 604800;
    if (lower > start) candidate += ((lower - start + step - 1) / step) * step;
  } else {
    time_t originalStamp = start, lowerStamp = max(start, lower);
    struct tm original, earliest; localtime_r(&originalStamp, &original); localtime_r(&lowerStamp, &earliest);
    int index = max(original.tm_year * 12 + original.tm_mon, earliest.tm_year * 12 + earliest.tm_mon);
    candidate = 0;
    for (; index < 200 * 12; ++index) {
      int year = index / 12 + 1900, month = index % 12;
      if (original.tm_mday > monthDays(year, month)) continue;
      struct tm at = original; at.tm_year = year - 1900; at.tm_mon = month;
      time_t stamp = mktime(&at);
      if (stamp >= lower && stamp >= start) { candidate = stamp; break; }
    }
    if (!candidate) return 0;
  }
  return until && candidate > until ? 0 : time_t(candidate);
}
struct AgendaEntry { cJSON *event = nullptr; time_t stamp = 0; };
std::vector<AgendaEntry> collectAgenda(time_t first, time_t last = 0) {
  std::vector<AgendaEntry> pinned, nearest;
  bool recent = !last, singleDay = last == first + 86400;
  cJSON *event;
  cJSON_ArrayForEach(event, eventArray()) {
    time_t after = -1;
    for (int n = 0; n < 4; ++n) {
      time_t stamp = nextOccurrence(event, first, after, recent);
      if (!stamp || (last && stamp >= last)) break;
      bool allDayToday = !eventHasTime(event) && (recent || singleDay) && localDay(stamp) <= localDay(first);
      if (allDayToday) {
        pinned.push_back({event, stamp});
        if (!jsonNumber(event, "r")) break;
        after = stamp; continue;
      }
      int index = 0;
      while (index < int(nearest.size()) && nearest[index].stamp <= stamp) ++index;
      if (index >= 3) break;
      nearest.insert(nearest.begin() + index, {event, stamp});
      if (nearest.size() > 3) nearest.pop_back();
      if (!jsonNumber(event, "r")) break;
      after = stamp;
    }
  }
  pinned.insert(pinned.end(), nearest.begin(), nearest.end());
  std::stable_sort(pinned.begin(), pinned.end(), [](const AgendaEntry &a, const AgendaEntry &b) { return a.stamp < b.stamp; });
  return pinned;
}
#include "AgendaPages.h"
void uiFooter(bool list) {
  int height = displayedRotation % 2 ? 300 : 400, width = displayedRotation % 2 ? 400 : 300;
  gfx->setDrawColor(1); gfx->setFont(u8g2_font_wqy12_t_gb2312);
  gfx->drawHLine(12, height - 25, width - 24);
  const char *text = list ? "KEY上 BOOT下 长KEY返回 长BOOT删除"
    : dayView ? "KEY前日 BOOT后日 长KEY月/日 长BOOT提醒"
              : "KEY前月 BOOT后月 长KEY月/日 长BOOT提醒";
  gfx->drawUTF8((width - gfx->getUTF8Width(text)) / 2, height - 8, text);
}
void drawDeleteDialog() {
  int width = displayedRotation % 2 ? 400 : 300, height = displayedRotation % 2 ? 300 : 400;
  int w = width - 40, h = 160, x = 20, y = (height - h) / 2;
  gfx->setDrawColor(0); gfx->drawRBox(x, y, w, h, 8);
  gfx->setDrawColor(1); gfx->drawRFrame(x, y, w, h, 8); gfx->drawRFrame(x + 2, y + 2, w - 4, h - 4, 7);
  gfx->setFont(u8g2_font_wqy16_t_gb2312); gfx->drawUTF8(x + 16, y + 28, "确定删除提醒？");
  fitText(x + 16, y + 56, deleteTargetTitle.c_str(), w - 32);
  gfx->setFont(u8g2_font_wqy12_t_gb2312);
  gfx->drawUTF8(x + 16, y + 81, deleteTargetRepeats ? "将删除整个重复系列" : "确认后同步删除PC日程，可在PC撤销");
  int bw = (w - 48) / 2, by = y + h - 52;
  gfx->drawRBox(x + 16, by, bw, 35, 5); gfx->drawRFrame(x + 32 + bw, by, bw, 35, 5);
  gfx->setFont(u8g2_font_wqy16_t_gb2312);
  const char *yes = "确认(KEY)", *no = "取消(BOOT)";
  gfx->setDrawColor(0); gfx->drawUTF8(x + 16 + (bw - gfx->getUTF8Width(yes)) / 2, by + 24, yes);
  gfx->setDrawColor(1); gfx->drawUTF8(x + 32 + bw + (bw - gfx->getUTF8Width(no)) / 2, by + 24, no);
}
void drawReminderList() {
  applyRotation(displayedRotation);
  int width = displayedRotation % 2 ? 400 : 300, height = displayedRotation % 2 ? 300 : 400;
  int count = reminderCount();
  selectedReminder = count ? constrain(selectedReminder, 0, count - 1) : 0;
  gfx->clearBuffer(); gfx->setDrawColor(1); gfx->setFont(u8g2_font_wqy16_t_gb2312);
  fitText(14, 49, uiNotice.length() ? uiNotice.c_str() : "全部提醒", width - 112);
  char text[80]; snprintf(text, sizeof(text), "%d / %d", count ? selectedReminder + 1 : 0, count);
  gfx->setFont(u8g2_font_7x14_tf); gfx->drawStr(width - 83, 48, text);
  if (!haveCalendarData || !count) {
    gfx->setFont(u8g2_font_wqy16_t_gb2312); gfx->drawUTF8(28, 115, haveCalendarData ? "暂无提醒" : "请先连接PC同步提醒");
  } else {
    int rows = (height - 88) / 42, first = (selectedReminder / rows) * rows;
    for (int row = 0; row < rows && first + row < count; ++row) {
      int index = first + row, y = 66 + row * 42;
      cJSON *event = cJSON_GetArrayItem(eventArray(), index);
      bool selected = index == selectedReminder;
      gfx->setDrawColor(1); if (selected) gfx->drawRBox(10, y - 2, width - 20, 40, 4);
      gfx->setDrawColor(selected ? 0 : 1); gfx->setFont(u8g2_font_wqy16_t_gb2312);
      fitText(17, y + 14, jsonText(event, "title"), width - 38);
      time_t stamp = jsonNumber(event, "s"); struct tm start; localtime_r(&stamp, &start);
      snprintf(text, sizeof(text), "%04d/%02d/%02d", start.tm_year + 1900, start.tm_mon + 1, start.tm_mday);
      String date = text;
      if (eventHasTime(event)) { snprintf(text, sizeof(text), " %02d:%02d", start.tm_hour, start.tm_min); date += text; }
      String detail = eventAllDay(event) ? date + " 全天" : date;
      int repeat = jsonNumber(event, "r");
      if (repeat) detail += repeat == 1 ? " 每天(整组)" : repeat == 2 ? " 每周(整组)" : " 每月(整组)";
      else if (*jsonText(event, "loc")) detail += " " + String(jsonText(event, "loc"));
      gfx->setFont(u8g2_font_wqy12_t_gb2312); fitText(17, y + 31, detail.c_str(), width - 38);
    }
  }
  uiFooter(true); if (confirmDelete) drawDeleteDialog(); sendThemedBuffer();
}
void drawDeviceCalendar() {
  ensureSelectedDay(); applyRotation(displayedRotation);
  bool landscape = displayedRotation % 2;
  int width = landscape ? 400 : 300, height = landscape ? 300 : 400;
  int year, month; monthParts(year, month);
  time_t stamp = time(nullptr); struct tm today, selected;
  localtime_r(&stamp, &today); localtime_r(&selectedDay, &selected);
  gfx->clearBuffer(); gfx->setDrawColor(1); gfx->setFont(u8g2_font_helvB18_tf);
  char text[96]; snprintf(text, sizeof(text), dayView ? "%04d/%02d/%02d" : "%04d / %02d", year, month + 1, selected.tm_mday);
  gfx->drawStr(((landscape ? CALENDAR_DIVIDER_X : width) - gfx->getStrWidth(text)) / 2, 58, text);
  gfx->setFont(u8g2_font_wqy12_t_gb2312);
  struct tm first = {}; first.tm_year = year - 1900; first.tm_mon = month; first.tm_mday = 1; first.tm_hour = 12;
  mktime(&first); int weekday = (first.tm_wday + 6) % 7, days = monthDays(year, month);
  int step = landscape ? 28 : 39;
  calendarWeeks = (weekday + days + 6) / 7;
  calendarFirstBaseline = 116;
  calendarLastBaseline = landscape ? height - 40 : 116 + (calendarWeeks - 1) * 27;
  const char *week[] = {"一","二","三","四","五","六","日"};
  for (int col = 0; col < 7; ++col) gfx->drawUTF8((landscape ? 20 : 23) + col * step, 86, week[col]);
  for (int day = 1; day <= days; ++day) {
    int cell = weekday + day - 1, x = (landscape ? 11 : 17) + (cell % 7) * step;
    int y = calendarFirstBaseline + (cell / 7) * (calendarLastBaseline - calendarFirstBaseline) / (calendarWeeks - 1);
    first.tm_mday = day; time_t noon = mktime(&first); bool occupied = false;
    cJSON *event; cJSON_ArrayForEach(event, eventArray()) { if (occursOn(event, noon)) { occupied = true; break; } }
    bool current = year == today.tm_year + 1900 && month == today.tm_mon && day == today.tm_mday;
    bool chosen = year == selected.tm_year + 1900 && month == selected.tm_mon && day == selected.tm_mday;
    gfx->setDrawColor(1);
    if (chosen) gfx->drawRBox(x - 1, y - 17, 27, 23, 4);
    else if (current) gfx->drawRFrame(x - 1, y - 17, 27, 23, 4);
    gfx->setDrawColor(chosen ? 0 : 1); gfx->setFont(u8g2_font_7x14_tf);
    snprintf(text, sizeof(text), "%2d", day); gfx->drawStr(x + 3, y, text);
    if (occupied) gfx->drawDisc(x + 23, y - 11, 1);
  }
  time_t rangeFirst = stamp, rangeLast = 0;
  String heading = "近期日程"; agendaScope = "recent";
  if (dayView) {
    rangeFirst = localMidnight(selectedDay); rangeLast = rangeFirst + 86400;
    snprintf(text, sizeof(text), "%d月%d日 日程", month + 1, selected.tm_mday); heading = text; agendaScope = "day";
  } else if (monthOffset) {
    first.tm_mday = 1; first.tm_hour = 0; first.tm_min = first.tm_sec = 0;
    rangeFirst = mktime(&first); ++first.tm_mon; rangeLast = mktime(&first);
    snprintf(text, sizeof(text), "%d月日程", month + 1); heading = text; agendaScope = "month";
  }
  auto agenda = collectAgenda(rangeFirst, rangeLast);
  int count = agenda.size();
  visibleAgendaCount = count; firstAgendaStamp = count ? agenda[0].stamp : 0;
  firstAgendaId = count ? jsonText(agenda[0].event, "id") : "none";
  int agendaX = landscape ? CALENDAR_DIVIDER_X + 13 : 15, agendaWidth = width - agendaX - 12;
  int agendaY = landscape ? 78 : calendarLastBaseline + 49;
  gfx->setDrawColor(1); gfx->setFont(u8g2_font_wqy16_t_gb2312);
  if (landscape) gfx->drawVLine(CALENDAR_DIVIDER_X, 37, height - 68);
  fitText(agendaX, landscape ? 50 : agendaY - 23, heading.c_str(), agendaWidth + 10);
  buildAgendaPages(agenda.data(), count, heading, agendaWidth, agendaY, height - 35);
  drawAgendaPage(agendaX, agendaWidth, landscape ? 50 : agendaY - 23);
  if (!count) gfx->drawUTF8(agendaX, agendaY + 20, "暂无安排");
  uiFooter(false); sendThemedBuffer();
}

time_t testDate(int year, int month, int day, int hour = 0, int minute = 0) {
  struct tm at = {}; at.tm_year = year - 1900; at.tm_mon = month - 1; at.tm_mday = day; at.tm_hour = hour; at.tm_min = minute;
  return mktime(&at);
}
void calendarLogicSelfTest() {
  cJSON *event = cJSON_CreateObject();
  cJSON_AddNumberToObject(event, "s", testDate(2026, 10, 26, 9));
  cJSON_AddNumberToObject(event, "e", 0); cJSON_AddNumberToObject(event, "u", 0);
  cJSON_AddNumberToObject(event, "r", 2); cJSON_AddBoolToObject(event, "a", false);
  auto set = [event](const char *key, int64_t value) { cJSON_SetNumberValue(cJSON_GetObjectItemCaseSensitive(event, key), value); };
  bool pass = nextOccurrence(event, testDate(2026, 10, 30)) == testDate(2026, 11, 2, 9);
  pass &= nextOccurrence(event, testDate(2026, 10, 30), testDate(2026, 11, 2, 9)) == testDate(2026, 11, 9, 9);
  set("s", testDate(2026, 1, 31, 9)); set("r", 3);
  pass &= nextOccurrence(event, testDate(2026, 2, 1)) == testDate(2026, 3, 31, 9);
  set("u", testDate(2026, 2, 28, 23, 59));
  pass &= nextOccurrence(event, testDate(2026, 2, 1)) == 0;
  set("u", 0); set("r", 1); set("s", testDate(2026, 10, 29));
  cJSON_ReplaceItemInObjectCaseSensitive(event, "a", cJSON_CreateBool(true));
  pass &= nextOccurrence(event, testDate(2026, 10, 30, 22)) == testDate(2026, 10, 30);
  cJSON_ReplaceItemInObjectCaseSensitive(event, "a", cJSON_CreateBool(false));
  set("r", 0); set("s", testDate(2026, 10, 30, 21)); set("e", testDate(2026, 10, 30, 22));
  pass &= nextOccurrence(event, testDate(2026, 10, 30, 21, 30)) == testDate(2026, 10, 30, 21);
  pass &= nextOccurrence(event, testDate(2026, 10, 30, 22)) == 0;
  // Timed recent entries expire at +30m, even if their scheduled end is later.
  pass &= nextOccurrence(event, testDate(2026, 10, 30, 21, 29), -1, true) == testDate(2026, 10, 30, 21);
  pass &= nextOccurrence(event, testDate(2026, 10, 30, 21, 30), -1, true) == 0;
  set("e", 0);
  pass &= nextOccurrence(event, testDate(2026, 10, 30, 21, 29), -1, true) == testDate(2026, 10, 30, 21);
  pass &= nextOccurrence(event, testDate(2026, 10, 30, 21, 30), -1, true) == 0;
  set("r", 1);
  pass &= nextOccurrence(event, testDate(2026, 10, 30, 21, 30), -1, true) == testDate(2026, 10, 31, 21);
  set("r", 0); set("s", testDate(2026, 10, 30));
  cJSON_ReplaceItemInObjectCaseSensitive(event, "a", cJSON_CreateBool(true));
  pass &= nextOccurrence(event, testDate(2026, 10, 30, 23, 59), -1, true) == testDate(2026, 10, 30);
  pass &= nextOccurrence(event, testDate(2026, 10, 31), -1, true) == 0;
  cJSON_Delete(event);
  Serial.printf("CALENDAR_LOGIC_SELFTEST %s cases=14\n", pass ? "PASS" : "FAIL");
}
