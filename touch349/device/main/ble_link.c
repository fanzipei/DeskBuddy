// Copyright 2026 fanzipei. SPDX-License-Identifier: Apache-2.0
#include "ble_link.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "nvs_flash.h"
#include "nimble/nimble_port.h"
#include "nimble/nimble_port_freertos.h"
#include "host/ble_hs.h"
#include "host/ble_uuid.h"
#include "services/gap/ble_svc_gap.h"
#include "services/gatt/ble_svc_gatt.h"

// Nordic UART UUIDs (little endian on NimBLE).
#define NUS_UUID(n) BLE_UUID128_INIT(0x9e,0xca,0xdc,0x24,0x0e,0xe5,0xa9,0xe0,0x93,0xf3,0xa3,0xb5,n,0x00,0x40,0x6e)
static const ble_uuid128_t service_uuid = NUS_UUID(1);
static const ble_uuid128_t rx_uuid = NUS_UUID(2);
static const ble_uuid128_t tx_uuid = NUS_UUID(3);
static uint16_t tx_handle;
static uint16_t connection = BLE_HS_CONN_HANDLE_NONE;
static bool subscribed;
static uint8_t own_addr_type;
static QueueHandle_t outgoing, ui_events;
static uint32_t sequence;
static const char *TAG = "touch349_ble";
typedef struct { char data[160]; } packet_t;

static void ui(link_event_t event) {
    if (xQueueSend(ui_events, &event, 0) != pdTRUE)
        ESP_LOGW(TAG, "UI event queue full");
}
static void enqueue(const char *text) {
    packet_t packet = {0};
    snprintf(packet.data, sizeof(packet.data), "%s\n", text);
    if (xQueueSend(outgoing, &packet, 0) != pdTRUE)
        ui((link_event_t){.kind=LINK_ERROR});
}
bool link_button(int button, bool test) {
    if (button < 1 || button > 3) return false;
    if (!subscribed || connection == BLE_HS_CONN_HANDLE_NONE) return false;
    packet_t packet;
    uint32_t seq = __atomic_add_fetch(&sequence, 1, __ATOMIC_RELAXED);
    snprintf(packet.data, sizeof(packet.data),
        "{\"v\":1,\"type\":\"button\",\"id\":%d,\"seq\":%lu,\"source\":\"%s\",\"ms\":%llu}\n",
        button, (unsigned long)seq, test ? "selftest" : "touch",
        (unsigned long long)(esp_timer_get_time()/1000));
    if (xQueueSend(outgoing, &packet, 0) != pdTRUE) return false;
    ESP_LOGI(TAG, "EVENT %s", packet.data);
    ui((link_event_t){.kind=LINK_SENT,.seq=seq,.button=button,.test=test});
    return true;
}
bool link_poll(link_event_t *event) { return xQueueReceive(ui_events,event,0)==pdTRUE; }

static int access_cb(uint16_t conn, uint16_t attr, struct ble_gatt_access_ctxt *ctx, void *arg) {
    if (ctx->op != BLE_GATT_ACCESS_OP_WRITE_CHR) return BLE_ATT_ERR_READ_NOT_PERMITTED;
    char command[40]; uint16_t length;
    if (OS_MBUF_PKTLEN(ctx->om) >= sizeof(command)) return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN;
    if (ble_hs_mbuf_to_flat(ctx->om,command,sizeof(command)-1,&length)) return BLE_ATT_ERR_UNLIKELY;
    command[length]=0;
    if (!strcmp(command,"HELLO")) {
        enqueue("{\"v\":1,\"type\":\"ready\",\"board\":\"touch349-v2\",\"buttons\":3}");
    } else if (!strncmp(command,"ACK:",4)) {
        char *end; unsigned long seq = strtoul(command+4,&end,10);
        if (!seq || *end) return BLE_ATT_ERR_UNLIKELY;
        ESP_LOGI(TAG,"PC_ACK seq=%lu",seq);
        ui((link_event_t){.kind=LINK_ACK,.seq=seq});
    } else if (strlen(command)==6 && !strncmp(command,"TEST:",5) && command[5]>='1' && command[5]<='3') {
        if (!link_button(command[5]-'0', true)) return BLE_ATT_ERR_INSUFFICIENT_RES;
    } else return BLE_ATT_ERR_REQ_NOT_SUPPORTED;
    return 0;
}
static const struct ble_gatt_chr_def characteristics[] = {
    {.uuid=&rx_uuid.u,.access_cb=access_cb,.flags=BLE_GATT_CHR_F_WRITE},
    {.uuid=&tx_uuid.u,.access_cb=access_cb,.val_handle=&tx_handle,.flags=BLE_GATT_CHR_F_NOTIFY},
    {0}
};
static const struct ble_gatt_svc_def services[] = {
    {.type=BLE_GATT_SVC_TYPE_PRIMARY,.uuid=&service_uuid.u,.characteristics=characteristics},{0}
};
static int gap_cb(struct ble_gap_event *event, void *arg);
static void advertise(void) {
    struct ble_hs_adv_fields fields={0}, scan={0};
    fields.flags=BLE_HS_ADV_F_DISC_GEN | BLE_HS_ADV_F_BREDR_UNSUP;
    fields.uuids128=(ble_uuid128_t *)&service_uuid; fields.num_uuids128=1; fields.uuids128_is_complete=1;
    const char *name="Touch349-Buttons";
    scan.name=(uint8_t *)name; scan.name_len=strlen(name); scan.name_is_complete=1;
    ESP_ERROR_CHECK(ble_gap_adv_set_fields(&fields));
    ESP_ERROR_CHECK(ble_gap_adv_rsp_set_fields(&scan));
    struct ble_gap_adv_params params={0};
    params.conn_mode=BLE_GAP_CONN_MODE_UND; params.disc_mode=BLE_GAP_DISC_MODE_GEN;
    int rc=ble_gap_adv_start(own_addr_type,NULL,BLE_HS_FOREVER,&params,gap_cb,NULL);
    ESP_LOGI(TAG,"ADVERTISING name=%s rc=%d",name,rc);
}
static int gap_cb(struct ble_gap_event *event, void *arg) {
    switch(event->type) {
    case BLE_GAP_EVENT_CONNECT:
        if (!event->connect.status) connection=event->connect.conn_handle;
        else advertise();
        break;
    case BLE_GAP_EVENT_DISCONNECT:
        connection=BLE_HS_CONN_HANDLE_NONE; subscribed=false;
        xQueueReset(outgoing);
        ui((link_event_t){.kind=LINK_STATUS,.connected=false});
        advertise(); break;
    case BLE_GAP_EVENT_SUBSCRIBE:
        if (event->subscribe.attr_handle==tx_handle) {
            subscribed=event->subscribe.cur_notify;
            ui((link_event_t){.kind=LINK_STATUS,.connected=subscribed});
            ESP_LOGI(TAG,"SUBSCRIBED %d",subscribed);
        } break;
    case BLE_GAP_EVENT_ADV_COMPLETE: advertise(); break;
    default: break;
    } return 0;
}
static void synced(void) {
    int rc=ble_hs_id_infer_auto(0,&own_addr_type); assert(!rc); advertise();
}
static void host_task(void *arg) { nimble_port_run(); nimble_port_freertos_deinit(); }
static void send_task(void *arg) {
    packet_t packet;
    while (true) {
        xQueueReceive(outgoing,&packet,portMAX_DELAY);
        uint16_t conn=connection;
        if (conn==BLE_HS_CONN_HANDLE_NONE || !subscribed) continue;
        size_t total=strlen(packet.data), offset=0;
        uint16_t mtu=ble_att_mtu(conn);
        size_t chunk=mtu>3?mtu-3:20;
        bool failed=false;
        while(offset<total) {
            size_t count=total-offset < chunk ? total-offset : chunk;
            int rc=BLE_HS_ENOMEM;
            for(int retry=0;retry<5;retry++) {
                if(connection!=conn || !subscribed) break;
                struct os_mbuf *om=ble_hs_mbuf_from_flat(packet.data+offset,count);
                rc=om?ble_gatts_notify_custom(conn,tx_handle,om):BLE_HS_ENOMEM;
                if(!rc) break;
                vTaskDelay(pdMS_TO_TICKS(20));
            }
            if(rc) {failed=true; break;}
            offset+=count;
        }
        if(failed) {
            ui((link_event_t){.kind=LINK_ERROR});
            // A reconnect discards any partially delivered JSON frame.
            ble_gap_terminate(conn,BLE_ERR_REM_USER_CONN_TERM);
        }
    }
}
void link_init(void) {
    outgoing=xQueueCreate(24,sizeof(packet_t)); ui_events=xQueueCreate(32,sizeof(link_event_t));
    assert(outgoing && ui_events);
    esp_err_t err=nvs_flash_init();
    if(err==ESP_ERR_NVS_NO_FREE_PAGES || err==ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase()); err=nvs_flash_init();
    }
    ESP_ERROR_CHECK(err); ESP_ERROR_CHECK(nimble_port_init());
    ble_hs_cfg.sync_cb=synced;
    ble_svc_gap_init(); ble_svc_gatt_init();
    assert(!ble_svc_gap_device_name_set("Touch349-Buttons"));
    assert(!ble_gatts_count_cfg(services)); assert(!ble_gatts_add_svcs(services));
    xTaskCreate(send_task,"ble_send",4096,NULL,3,NULL);
    nimble_port_freertos_init(host_task);
}
