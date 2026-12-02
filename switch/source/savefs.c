#include "savefs.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int parse_uid(const char *hex, AccountUid *uid)
{
    char first[17];
    char second[17];
    uint64_t parts[2];

    if (!hex || hex[0] == '\0') {
        return 0;
    }
    if (strlen(hex) != 32 || sizeof(AccountUid) != sizeof(parts)) {
        return -1;
    }
    memcpy(first, hex, 16);
    first[16] = '\0';
    memcpy(second, hex + 16, 16);
    second[16] = '\0';
    parts[0] = strtoull(first, NULL, 16);
    parts[1] = strtoull(second, NULL, 16);
    memcpy(uid, parts, sizeof(parts));
    return 1;
}

int p5r_savefs_locate(p5r_savefs *save, const p5r_config *config, char *err,
                      size_t errlen)
{
    AccountUid wanted_uid;
    int have_uid;
    FsSaveDataInfoReader reader;
    FsSaveDataInfo infos[16];
    s64 count = 0;
    Result rc;
    int found = 0;

    memset(save, 0, sizeof(*save));
    snprintf(save->device, sizeof(save->device), "p5r");
    /* fsdevMountSaveData() names the device "p5r"; stdio paths need "p5r:". */
    snprintf(save->root, sizeof(save->root), "%s:", save->device);

    have_uid = parse_uid(config->uid_hex, &wanted_uid);
    if (have_uid < 0) {
        snprintf(err, errlen, "config.ini 'uid' must be 32 hex characters");
        return -1;
    }

    rc = fsOpenSaveDataInfoReader(&reader, FsSaveDataSpaceId_All);
    if (R_FAILED(rc)) {
        snprintf(err, errlen,
                 "Cannot read the console's save data list (0x%08x).\n"
                 "Run this app in full-memory mode (hold R while starting it).",
                 rc);
        return -1;
    }

    while (!found) {
        rc = fsSaveDataInfoReaderRead(&reader, infos, 16, &count);
        if (R_FAILED(rc) || count <= 0) {
            break;
        }
        for (s64 i = 0; i < count && !found; i++) {
            if (infos[i].save_data_type != FsSaveDataType_Account) {
                continue;
            }
            if (have_uid == 1 &&
                memcmp(&infos[i].uid, &wanted_uid, sizeof(wanted_uid)) != 0) {
                continue;
            }
            for (int t = 0; t < config->title_id_count; t++) {
                uint64_t title = strtoull(config->title_ids[t], NULL, 16);
                if (title != infos[i].application_id) {
                    continue;
                }
                save->title_id = infos[i].application_id;
                save->uid = infos[i].uid;
                found = 1;
                break;
            }
        }
    }
    fsSaveDataInfoReaderClose(&reader);

    if (!found) {
        snprintf(err, errlen,
                 "No Persona 5 Royal save data was found.\n\n"
                 "Start the game once and save, then try again.\n"
                 "Looking for title %s.",
                 p5r_config_title_id(config, 0));
        return -1;
    }
    return 0;
}

int p5r_savefs_mount(p5r_savefs *save, char *err, size_t errlen)
{
    Result rc = fsdevMountSaveData(save->device, save->title_id, save->uid);

    if (R_FAILED(rc)) {
        snprintf(err, errlen,
                 "Cannot mount the save data (0x%08x).\n\n"
                 "Run this app in full-memory mode (hold R while starting\n"
                 "it from the homebrew menu) and try again.",
                 rc);
        return -1;
    }
    save->mounted = 1;
    return 0;
}

void p5r_savefs_unmount(p5r_savefs *save)
{
    if (save->mounted) {
        fsdevUnmountDevice(save->device);
        save->mounted = 0;
    }
}

const char *p5r_savefs_root(const p5r_savefs *save)
{
    return save->root;
}

void p5r_savefs_uid_string(const p5r_savefs *save, char out[33])
{
    uint64_t parts[2];
    memcpy(parts, &save->uid, sizeof(parts));
    snprintf(out, 33, "%016llx%016llx", (unsigned long long)parts[0],
             (unsigned long long)parts[1]);
}

int p5r_savefs_commit(p5r_savefs *save, char *err, size_t errlen)
{
    Result rc = fsdevCommitDevice(save->device);
    if (R_FAILED(rc)) {
        snprintf(err, errlen, "Cannot commit the save data (0x%08x)", rc);
        return -1;
    }
    return 0;
}
