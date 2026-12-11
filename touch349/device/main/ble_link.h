#pragma once
#include <stdbool.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef enum { LINK_STATUS, LINK_SENT, LINK_ACK, LINK_ERROR } link_event_kind_t;
typedef struct {
    link_event_kind_t kind;
    uint32_t seq;
    int button;
    bool connected;
    bool test;
} link_event_t;
void link_init(void);
bool link_button(int button, bool test);
bool link_poll(link_event_t *event);
#ifdef __cplusplus
}
#endif
