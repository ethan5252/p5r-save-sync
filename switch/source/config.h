/* config.ini parsing for the Switch client. */
#pragma once

#include <stddef.h>

#define P5R_BASE_DIR "sdmc:/switch/p5r-sync"
#define P5R_CONFIG_PATH P5R_BASE_DIR "/config.ini"
#define P5R_STATE_PATH P5R_BASE_DIR "/state.txt"
#define P5R_TMP_DIR P5R_BASE_DIR "/tmp"
#define P5R_BACKUP_DIR P5R_BASE_DIR "/backups"
#define P5R_DEFAULT_TITLE "01005CA01580E000"
#define P5R_MAX_TITLE_IDS 4

typedef struct {
    char server[64];
    int port;
    char token[129];
    char title_ids[P5R_MAX_TITLE_IDS][24];
    int title_id_count;
    int auto_sync;
    char device[32];
    char uid_hex[33]; /* optional: pick a specific user's save data */
} p5r_config;

int p5r_config_load(p5r_config *config, const char *path, char *err, size_t errlen);
const char *p5r_config_title_id(const p5r_config *config, int index);
