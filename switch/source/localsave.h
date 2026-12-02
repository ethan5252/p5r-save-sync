/* Reading/writing the mounted save data plus local state and backups. */
#pragma once

#include <stddef.h>
#include <stdint.h>

#include "manifest.h"

/* Returns 1 when a state file was read, 0 when there is none. */
int p5r_state_read(const char *path, char *last_id, size_t last_id_len);

int p5r_state_write(const char *path, const char *last_id, int64_t when,
                    char *err, size_t errlen);

/* Copy every file of the current save data into a timestamped backup folder. */
int p5r_backup_save(const char *root, const char *backup_root,
                    const p5r_entry_list *current, const char *label,
                    char *out_dir, size_t out_dir_len, char *err, size_t errlen);

/* Replace the save data with the files referenced by manifest, which must
 * already exist in blob_dir as files named by their SHA-256. */
int p5r_apply_manifest(const char *root, const char *blob_dir,
                       const p5r_manifest *manifest, const char *device,
                       char *err, size_t errlen);
