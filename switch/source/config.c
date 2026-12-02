#include "config.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void seterr(char *err, size_t errlen, const char *message)
{
    if (err && errlen) {
        snprintf(err, errlen, "%s", message);
    }
}

static char *trim(char *text)
{
    char *end;

    while (*text && isspace((unsigned char)*text)) {
        text++;
    }
    end = text + strlen(text);
    while (end > text && isspace((unsigned char)end[-1])) {
        *--end = '\0';
    }
    return text;
}

static void strip_quotes(char *text)
{
    size_t len = strlen(text);
    if (len >= 2 &&
        ((text[0] == '"' && text[len - 1] == '"') ||
         (text[0] == '\'' && text[len - 1] == '\''))) {
        memmove(text, text + 1, len - 2);
        text[len - 2] = '\0';
    }
}

static int valid_title(const char *value)
{
    size_t i;
    if (strlen(value) != 16) {
        return 0;
    }
    for (i = 0; i < 16; i++) {
        if (!isxdigit((unsigned char)value[i])) {
            return 0;
        }
    }
    return 1;
}

static void add_title_id(p5r_config *config, const char *value)
{
    if (config->title_id_count >= P5R_MAX_TITLE_IDS || !valid_title(value)) {
        return;
    }
    for (int i = 0; i < config->title_id_count; i++) {
        if (strcmp(config->title_ids[i], value) == 0) {
            return;
        }
    }
    for (size_t i = 0; i < strlen(value); i++) {
        config->title_ids[config->title_id_count][i] = (char)tolower((unsigned char)value[i]);
    }
    config->title_ids[config->title_id_count][16] = '\0';
    config->title_id_count++;
}

static void parse_title_list(p5r_config *config, char *value)
{
    char *token;
    for (token = strtok(value, ", "); token; token = strtok(NULL, ", ")) {
        add_title_id(config, token);
    }
}

static void copy_field(char *target, size_t size, const char *value)
{
    snprintf(target, size, "%s", value);
}

int p5r_config_load(p5r_config *config, const char *path, char *err, size_t errlen)
{
    FILE *file;
    char line[512];

    memset(config, 0, sizeof(*config));
    config->port = 8787;
    config->auto_sync = 1;
    copy_field(config->device, sizeof(config->device), "switch");

    file = fopen(path, "r");
    if (!file) {
        snprintf(err, errlen,
                 "Cannot open %s.\n\nCopy the config.ini printed by 'p5r-sync pair'\nto that path on the SD card.",
                 path);
        return -1;
    }

    while (fgets(line, sizeof(line), file)) {
        char *text = trim(line);
        char *equals;
        char *key;
        char *value;

        if (*text == '\0' || *text == '#' || *text == ';' || *text == '[') {
            continue;
        }
        equals = strchr(text, '=');
        if (!equals) {
            continue;
        }
        *equals = '\0';
        key = trim(text);
        value = trim(equals + 1);
        strip_quotes(value);

        if (strcmp(key, "server") == 0) {
            copy_field(config->server, sizeof(config->server), value);
        } else if (strcmp(key, "port") == 0) {
            config->port = atoi(value);
        } else if (strcmp(key, "token") == 0) {
            copy_field(config->token, sizeof(config->token), value);
        } else if (strcmp(key, "title_id") == 0 || strcmp(key, "title_ids") == 0) {
            parse_title_list(config, value);
        } else if (strcmp(key, "auto") == 0) {
            config->auto_sync = atoi(value) != 0;
        } else if (strcmp(key, "device") == 0) {
            copy_field(config->device, sizeof(config->device), value);
        } else if (strcmp(key, "uid") == 0) {
            copy_field(config->uid_hex, sizeof(config->uid_hex), value);
        }
    }
    fclose(file);

    if (config->server[0] == '\0') {
        seterr(err, errlen, "config.ini is missing 'server = <PC address>'");
        return -1;
    }
    if (config->token[0] == '\0') {
        seterr(err, errlen, "config.ini is missing 'token = <pairing token>'");
        return -1;
    }
    if (config->port <= 0 || config->port > 65535) {
        seterr(err, errlen, "config.ini has an invalid port");
        return -1;
    }
    if (config->uid_hex[0] != '\0' && strlen(config->uid_hex) != 32) {
        seterr(err, errlen, "config.ini 'uid' must be 32 hex characters");
        return -1;
    }
    if (config->title_id_count == 0) {
        add_title_id(config, P5R_DEFAULT_TITLE);
    }
    return 0;
}

const char *p5r_config_title_id(const p5r_config *config, int index)
{
    if (index < 0 || index >= config->title_id_count) {
        return "";
    }
    return config->title_ids[index];
}
