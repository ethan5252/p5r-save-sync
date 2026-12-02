/* Locating and mounting Persona 5 Royal's save data. */
#pragma once

#include <stddef.h>
#include <stdint.h>
#include <switch.h>

#include "config.h"

typedef struct {
    uint64_t title_id;
    AccountUid uid;
    char device[16];
    char root[17];
    int mounted;
} p5r_savefs;

/* Find the account save slot for any configured title id. */
int p5r_savefs_locate(p5r_savefs *save, const p5r_config *config, char *err,
                      size_t errlen);

/* Mount it as "<device>:" so normal stdio can read and write the files. */
int p5r_savefs_mount(p5r_savefs *save, char *err, size_t errlen);

void p5r_savefs_unmount(p5r_savefs *save);

/* Root path usable with p5r_scan_dir(), e.g. "p5r:". */
const char *p5r_savefs_root(const p5r_savefs *save);

/* 32 hex characters identifying the Switch user. */
void p5r_savefs_uid_string(const p5r_savefs *save, char out[33]);

/* Save data writes are only durable after a commit. */
int p5r_savefs_commit(p5r_savefs *save, char *err, size_t errlen);
