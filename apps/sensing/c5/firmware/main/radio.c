// ESP-IDF 5.5.3, ESP32-C5. Provision a separate identity partition over USB.
#include "esp_app_desc.h"
#include "esp_event.h"
#include "esp_https_ota.h"
#include "esp_netif.h"
#include "esp_ota_ops.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "nvs_flash.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
  uint32_t timestamp;
  int8_t rssi;
  uint8_t data[106];
} sample_t;

static QueueHandle_t samples;
static char auth[80], root[2048], host[64], upload[112], image[112];
static volatile bool pending;
static uint8_t target[6];
static volatile unsigned callbacks, matches, last_len;
static bool connected;
static portMUX_TYPE lock = portMUX_INITIALIZER_UNLOCKED;

static void radio_event(void *ctx, esp_event_base_t base, int32_t id,
                        void *arg) {
  if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
    wifi_ap_record_t ap;
    if (esp_wifi_sta_get_ap_info(&ap) != ESP_OK)
      return;
    portENTER_CRITICAL(&lock);
    memcpy(target, ap.bssid, 6);
    connected = true;
    portEXIT_CRITICAL(&lock);
    printf("Associated channel %d\n", ap.primary);
  } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
    portENTER_CRITICAL(&lock);
    connected = false;
    portEXIT_CRITICAL(&lock);
    puts("Reconnecting");
    esp_wifi_connect();
  }
}

static void receive(void *ctx, wifi_csi_info_t *i) {
  if (!i || !i->buf)
    return;
  callbacks++;
  portENTER_CRITICAL(&lock);
  bool match = connected && !memcmp(i->mac, target, 6);
  portEXIT_CRITICAL(&lock);
  if (!match)
    return;
  matches++;
  last_len = i->len;
  if (i->len != 106)
    return;
  // Bound the reporting rate, including during a burst of replies.
  static uint32_t previous;
  uint32_t now = (uint32_t)esp_timer_get_time();
  if (now - previous < 70000)
    return;
  previous = now;
  sample_t s = {.timestamp = now, .rssi = i->rx_ctrl.rssi};
  memcpy(s.data, i->buf, sizeof s.data);
  memset(s.data, 0, 4);
  xQueueSend(samples, &s, 0);
}

static void read_key(nvs_handle_t n, const char *key, char *out,
                     size_t capacity) {
  ESP_ERROR_CHECK(nvs_get_str(n, key, out, &capacity));
}
static void setup_wifi(void) {
  wifi_config_t cfg = {0};
  nvs_handle_t n;
  ESP_ERROR_CHECK(nvs_flash_init_partition("identity"));
  ESP_ERROR_CHECK(
      nvs_open_from_partition("identity", "node", NVS_READONLY, &n));
  char ssid[33], pass[65];
  read_key(n, "ssid", ssid, sizeof ssid);
  read_key(n, "pass", pass, sizeof pass);
  memcpy(cfg.sta.ssid, ssid, strlen(ssid));
  memcpy(cfg.sta.password, pass, strlen(pass));
  cfg.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
  read_key(n, "host", host, sizeof host);
  read_key(n, "anchor", root, sizeof root);
  read_key(n, "token", auth, sizeof auth);
  nvs_close(n);
  snprintf(upload, sizeof upload, "https://%s:8843/frame", host);
  snprintf(image, sizeof image, "https://%s:8843/firmware", host);
  ESP_ERROR_CHECK(esp_netif_init());
  ESP_ERROR_CHECK(esp_event_loop_create_default());
  esp_netif_create_default_wifi_sta();
  wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
  ESP_ERROR_CHECK(esp_wifi_init(&init));
  ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
  ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
  ESP_ERROR_CHECK(esp_event_handler_register(
      WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED, radio_event, NULL));
  ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP,
                                             radio_event, NULL));
  ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &cfg));
  ESP_ERROR_CHECK(esp_wifi_start());
  ESP_ERROR_CHECK(esp_wifi_set_band_mode(WIFI_BAND_MODE_5G_ONLY));
  // Restrict this station to a single L-LTF format regardless of AP
  // capabilities.
  ESP_ERROR_CHECK(esp_wifi_set_protocol(WIFI_IF_STA, WIFI_PROTOCOL_11A));

  ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
  // Station mode receives our link without enabling promiscuous reception.
  wifi_csi_config_t c = {.enable = true,
                         .acquire_csi_legacy = true,
                         .acquire_csi_force_lltf = true,
                         .acquire_csi_ht20 = true,
                         .acquire_csi_ht40 = true,
                         .acquire_csi_he_stbc_mode = 2};
  ESP_ERROR_CHECK(esp_wifi_set_csi_config(&c));
  ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(receive, NULL));
  ESP_ERROR_CHECK(esp_wifi_set_csi(true));
  ESP_ERROR_CHECK(esp_wifi_connect());
}

static esp_err_t credentials(esp_http_client_handle_t client) {
  return esp_http_client_set_header(client, "Authorization", auth);
}
static esp_http_client_config_t tls(const char *url) {
  return (esp_http_client_config_t){.url = url,
                                    .cert_pem = root,
                                    .common_name = "receiver.internal",
                                    .disable_auto_redirect = true,
                                    .timeout_ms = 4500,
                                    .keep_alive_enable = true};
}

static void upgrade(void) {
  const esp_partition_t *invalid = esp_ota_get_last_invalid_partition();
  esp_app_desc_t prior;
  bool failed =
      invalid && esp_ota_get_partition_description(invalid, &prior) == ESP_OK;
  esp_http_client_config_t http = tls(image);
  esp_https_ota_config_t ota = {.http_config = &http,
                                .http_client_init_cb = credentials};
  esp_https_ota_handle_t session;
  if (esp_https_ota_begin(&ota, &session) != ESP_OK)
    return;
  esp_app_desc_t desc;
  const esp_app_desc_t *current = esp_app_get_description();
  if (esp_https_ota_get_img_desc(session, &desc) != ESP_OK ||
      strncmp(desc.project_name, current->project_name,
              sizeof desc.project_name) ||
      !memchr(desc.version, 0, sizeof desc.version) ||
      strtoul(desc.version, NULL, 10) <= strtoul(current->version, NULL, 10)) {
    esp_https_ota_abort(session);
    return;
  }
  // Never repeatedly boot the release that just rolled back.
  if (failed && !strncmp(prior.version, desc.version, sizeof prior.version)) {
    esp_https_ota_abort(session);
    return;
  }
  esp_err_t result;
  do {
    result = esp_https_ota_perform(session);
  } while (result == ESP_ERR_HTTPS_OTA_IN_PROGRESS);
  if (result != ESP_OK || !esp_https_ota_is_complete_data_received(session)) {
    esp_https_ota_abort(session);
    return;
  }
  if (esp_https_ota_finish(session) == ESP_OK)
    esp_restart();
}

static void deadline(void *arg) {
  if (pending)
    esp_ota_mark_app_invalid_rollback_and_reboot();
}

void app_main(void) {
  const esp_partition_t *part = esp_ota_get_running_partition();
  esp_ota_img_states_t status;
  pending = esp_ota_get_state_partition(part, &status) == ESP_OK &&
            status == ESP_OTA_IMG_PENDING_VERIFY;
  if (pending) {
    esp_timer_handle_t timer;
    esp_timer_create_args_t args = {.callback = deadline, .name = "rollback"};
    ESP_ERROR_CHECK(esp_timer_create(&args, &timer));
    ESP_ERROR_CHECK(esp_timer_start_once(timer, 90000000));
  }
  samples = xQueueCreate(24, sizeof(sample_t));
  configASSERT(samples);
  printf("Radio release %s slot %s pending %d\n",
         esp_app_get_description()->version, part->label, pending);
  setup_wifi();
  uint32_t boot = esp_random(), seq = 0;
  unsigned good = 0;
  int64_t retry = 0;
  esp_http_client_config_t config = tls(upload);
  config.method = HTTP_METHOD_POST;
  esp_http_client_handle_t client = esp_http_client_init(&config);
  configASSERT(client);
  ESP_ERROR_CHECK(credentials(client));
  static char body[3000];
  const char *hex = "0123456789abcdef";
  for (;;) {
    vTaskDelay(pdMS_TO_TICKS(90));
    portENTER_CRITICAL(&lock);
    bool up = connected;
    portEXIT_CRITICAL(&lock);
    if (!up) {
      xQueueReset(samples);
      good = 0;
      continue;
    }
    int used = snprintf(body, sizeof body, "%s %lu %lu %s %u\n",
                        esp_app_get_description()->version, (unsigned long)boot,
                        (unsigned long)++seq, part->label, pending);
    sample_t s;
    int count = 0;
    while (count < 12 && xQueueReceive(samples, &s, 0)) {
      if ((uint32_t)(esp_timer_get_time() - s.timestamp) > 1500000)
        continue;
      int first = used;
      used += snprintf(body + used, sizeof body - used, "CSI %lu %d ",
                       (unsigned long)s.timestamp, s.rssi);
      for (int j = 0; j < sizeof s.data; j++) {
        body[used++] = hex[s.data[j] >> 4];
        body[used++] = hex[s.data[j] & 15];
      }
      body[used++] = '\n';
      fwrite(body + first, 1, used - first, stdout);
      count++;
    }
    esp_http_client_set_post_field(client, body, used);
    int code = esp_http_client_perform(client) == ESP_OK
                   ? esp_http_client_get_status_code(client)
                   : 0;
    if (seq % 60 == 1)
      printf("Report %d samples %d callbacks %u matched %u length %u\n", code,
             count, callbacks, matches, last_len);
    if (code != 204 && code != 200) {
      good = 0;
      esp_http_client_close(client);
      vTaskDelay(pdMS_TO_TICKS(1600));
      continue;
    }
    if (!count)
      good = 0;
    if (pending && count && ++good >= 15) {
      ESP_ERROR_CHECK(esp_ota_mark_app_valid_cancel_rollback());
      pending = false;
      puts("Firmware confirmed");
    }
    if (!pending && code == 200 && esp_timer_get_time() > retry) {
      esp_http_client_close(client);
      upgrade();
      retry = esp_timer_get_time() + 300000000;
    }
  }
}
