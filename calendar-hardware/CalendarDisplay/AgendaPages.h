#pragma once
#include <vector>

struct AgendaTextLine { String text; int y; };
struct AgendaTextPage { std::vector<AgendaTextLine> lines; unsigned characters = 0; };
std::vector<AgendaTextPage> agendaPages;
size_t agendaPageIndex = 0;
uint32_t agendaPageSince = 0, agendaLayoutCRC = 0;
bool haveAgendaLayout = false;
size_t agendaSourceBytes = 0, agendaRenderedBytes = 0;

std::vector<String> wrapAgendaText(const char *text, int width) {
  std::vector<String> lines;
  String line;
  const char *cursor = text;
  while (*cursor) {
    if (*cursor == '\r') { ++cursor; continue; }
    if (*cursor == '\n') { lines.push_back(line); line = ""; ++cursor; continue; }
    uint8_t first = uint8_t(*cursor);
    int bytes = first < 128 ? 1 : (first & 0xe0) == 0xc0 ? 2 : (first & 0xf0) == 0xe0 ? 3 : 4;
    char character[5] = {}; int count = 0;
    while (count < bytes && cursor[count]) { character[count] = cursor[count]; ++count; }
    String candidate = line + character;
    if (line.length() && gfx->getUTF8Width(candidate.c_str()) > width) {
      lines.push_back(line); line = character;
    } else line = candidate;
    cursor += count;
  }
  if (line.length() || lines.empty()) lines.push_back(line);
  return lines;
}
unsigned utf8Characters(const String &text) {
  unsigned count = 0;
  for (unsigned i = 0; i < text.length(); ++i) if ((uint8_t(text[i]) & 0xc0) != 0x80) ++count;
  return count;
}
size_t textBodyBytes(const char *text) {
  size_t count = 0;
  for (; *text; ++text) if (*text != '\r' && *text != '\n') ++count;
  return count;
}
String agendaWhen(const AgendaEntry &entry, bool day) {
  struct tm at; localtime_r(&entry.stamp, &at); char text[48];
  if (eventAllDay(entry.event)) {
    snprintf(text, sizeof(text), "%02d/%02d 全天", at.tm_mon + 1, at.tm_mday);
  } else if (!eventHasTime(entry.event)) {
    snprintf(text, sizeof(text), "%02d/%02d", at.tm_mon + 1, at.tm_mday);
  } else if (day) snprintf(text, sizeof(text), "%02d:%02d", at.tm_hour, at.tm_min);
  else snprintf(text, sizeof(text), "%02d/%02d %02d:%02d", at.tm_mon + 1, at.tm_mday, at.tm_hour, at.tm_min);
  return text;
}
void resetAgendaReading() { agendaPageIndex = 0; agendaPageSince = millis(); }
uint32_t agendaPageDuration() {
  return agendaPages.empty() ? 8000 : constrain(agendaPages[agendaPageIndex].characters * 150U, 8000U, 16000U);
}
void advanceAgendaPage() {
  if (agendaPages.size() > 1) agendaPageIndex = (agendaPageIndex + 1) % agendaPages.size();
  agendaPageSince = millis();
}
void buildAgendaPages(AgendaEntry *items, int count, const String &heading, int width, int top, int bottom) {
  gfx->setFont(u8g2_font_wqy16_t_gb2312);
  String signature = heading + "/" + width + "/" + top + "/" + bottom;
  for (int i = 0; i < count; ++i) {
    signature += String("|") + agendaWhen(items[i], dayView) + "|" + jsonText(items[i].event, "id")
      + "|" + jsonText(items[i].event, "title") + "|" + jsonText(items[i].event, "loc");
  }
  uint32_t checksum = crc32(reinterpret_cast<const uint8_t *>(signature.c_str()), signature.length());
  if (haveAgendaLayout && checksum == agendaLayoutCRC) return;
  haveAgendaLayout = true; agendaLayoutCRC = checksum;
  agendaPages.clear(); resetAgendaReading(); agendaSourceBytes = agendaRenderedBytes = 0;
  if (!count) return;
  agendaPages.push_back({}); int y = top;
  auto newPage = [&]() { agendaPages.push_back({}); y = top; };
  auto addLine = [&](const String &text, bool body) {
    agendaPages.back().lines.push_back({text, y}); y += 18;
    if (body) { agendaRenderedBytes += text.length(); agendaPages.back().characters += utf8Characters(text); }
  };
  for (int i = 0; i < count; ++i) {
    const char *title = jsonText(items[i].event, "title"), *location = jsonText(items[i].event, "loc");
    auto body = wrapAgendaText(title, width);
    if (*location) {
      auto extra = wrapAgendaText(location, width);
      body.insert(body.end(), extra.begin(), extra.end());
    }
    agendaSourceBytes += textBodyBytes(title) + textBodyBytes(location);
    int span = int(body.size()) * 18;
    // Keep an entry together when it fits on a page. Split longer entries with
    // a repeated date header, preserving every UTF-8 character without ellipses.
    if (!agendaPages.back().lines.empty() &&
        (y > bottom - 36 || (span <= bottom - top && y + span > bottom))) newPage();
    String when = agendaWhen(items[i], dayView);
    addLine(when, false);
    for (const auto &line : body) {
      if (y > bottom) { newPage(); addLine(when + " 续", false); }
      addLine(line, true);
    }
    y += 8;
  }
}
void drawAgendaPage(int x, int panelWidth, int headingY) {
  if (agendaPages.empty()) return;
  if (agendaPages.size() > 1) {
    char text[24]; snprintf(text, sizeof(text), "%u/%u", unsigned(agendaPageIndex + 1), unsigned(agendaPages.size()));
    gfx->setFont(u8g2_font_6x12_tf); gfx->drawStr(x + panelWidth - gfx->getStrWidth(text), headingY, text);
  }
  gfx->setFont(u8g2_font_wqy16_t_gb2312);
  for (const auto &line : agendaPages[agendaPageIndex].lines) gfx->drawUTF8(x, line.y, line.text.c_str());
}
void agendaWrapSelfTest() {
  gfx->setFont(u8g2_font_wqy16_t_gb2312);
  const char *sample = "完整的中文日程标题需要自动换行，保留全部内容。\n会议室ABC-0123456789及详细地点";
  auto lines = wrapAgendaText(sample, 153); String joined;
  bool pass = true;
  for (const auto &line : lines) { joined += line; pass &= gfx->getUTF8Width(line.c_str()) <= 153; }
  String expected = sample; expected.replace("\n", "");
  pass &= joined == expected;
  Serial.printf("AGENDA_WRAP_SELFTEST %s lines=%u bytes=%u\n", pass ? "PASS" : "FAIL", unsigned(lines.size()), unsigned(joined.length()));
}
