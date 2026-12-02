#include <stdio.h>
#include <string.h>
#include <switch.h>

#include "config.h"
#include "localsave.h"
#include "net.h"
#include "savefs.h"
#include "sync.h"
#include "ui.h"
#include "util.h"

static p5r_config config;
static p5r_savefs savefs;
static p5r_sync_ctx sync_ctx;

static void progress_cb(const char *line, void *userdata)
{
    (void)userdata;
    ui_log(line);
}

static int conflict_cb(void *userdata, const char *remote_id,
                       int64_t remote_created, int first_sync)
{
    char when[32];
    char remote_info[96];
    char local_info[64];

    (void)userdata;
    p5r_format_time(remote_created, when);
    snprintf(remote_info, sizeof(remote_info), "%s (%.16s)", when, remote_id);
    snprintf(local_info, sizeof(local_info), "the save on this console");

    return ui_choice(
        first_sync ? "First sync: two different saves"
                   : "Both saves changed since the last sync",
        "Keep this Switch save (upload to PC)",
        "Keep the PC save (download to Switch)",
        remote_info, local_info, 1);
}

static void run_sync(p5r_sync_mode mode, int wait_for_key, char *message,
                     size_t message_len)
{
    char summary[192] = "";
    int result;

    ui_clear();
    ui_printf("\n  Syncing ...\n\n");
    ui_update();

    result = p5r_sync_run(&sync_ctx, mode, progress_cb, NULL, summary,
                          sizeof(summary));
    if (summary[0] == '\0') {
        snprintf(summary, sizeof(summary), "%s",
                 result == P5R_SYNC_OK ? "Done." : "Sync failed.");
    }
    snprintf(message, message_len, "%s", summary);

    if (wait_for_key) {
        ui_printf("\n  %s\n\n  Press any button.", summary);
        ui_update();
        ui_wait(UI_ANY, -1);
    }
}

static void draw_menu(const char *message)
{
    char uid[33];

    p5r_savefs_uid_string(&savefs, uid);

    ui_clear();
    ui_printf("\n  P5R Save Sync  1.0.0\n");
    ui_printf("  ========================================\n");
    ui_printf("  PC        %s:%d\n", config.server, config.port);
    ui_printf("  Title     %s\n", p5r_config_title_id(&config, 0));
    ui_printf("  User      %.16s\n", uid);
    ui_printf("  Last sync %.16s\n",
              sync_ctx.last_id[0] ? sync_ctx.last_id : "never");
    ui_printf("  ----------------------------------------\n");
    ui_printf("  A  Sync now          X  Upload to PC\n");
    ui_printf("  Y  Download to here  B  Exit\n");
    ui_printf("  ----------------------------------------\n\n");
    if (message && message[0]) {
        ui_printf("  %s\n\n", message);
    }
    ui_update();
}

int main(int argc, char **argv)
{
    char err[512];
    char message[192] = "";
    int exit_code = 0;

    (void)argc;
    (void)argv;

    ui_init();
    ui_printf("\n  Starting P5R Save Sync ...\n");
    ui_update();

    /*
     * libnx initializes fs and mounts sdmc: as the default device at startup,
     * so calling fsdevMountSdmc() unconditionally fails because the device is
     * already present. Only mount it if it is really missing.
     */
    if (fsdevGetDeviceFileSystem("sdmc") == NULL &&
        R_FAILED(fsdevMountSdmc())) {
        ui_error("SD card error", "The SD card could not be mounted.",
                 "Insert the SD card and restart the app.");
        exit_code = 1;
        goto cleanup;
    }

    socketInitializeDefault();
    if (p5r_http_init(err, sizeof(err)) != 0) {
        ui_error("Network error", err, "Reboot the console and try again.");
        exit_code = 1;
        goto cleanup;
    }

    if (p5r_config_load(&config, P5R_CONFIG_PATH, err, sizeof(err)) != 0) {
        ui_error("Configuration needed", err,
                 "Put the config.ini from 'p5r-sync pair' at\n"
                 "sdmc:/switch/p5r-sync/config.ini and launch again.");
        exit_code = 1;
        goto cleanup;
    }
    if (p5r_savefs_locate(&savefs, &config, err, sizeof(err)) != 0) {
        ui_error("Save data not found", err, NULL);
        exit_code = 1;
        goto cleanup;
    }
    if (p5r_savefs_mount(&savefs, err, sizeof(err)) != 0) {
        ui_error("Cannot open the save data", err, NULL);
        exit_code = 1;
        goto cleanup;
    }

    p5r_state_read(P5R_STATE_PATH, sync_ctx.last_id, sizeof(sync_ctx.last_id));
    sync_ctx.config = &config;
    sync_ctx.save = &savefs;
    sync_ctx.conflict = conflict_cb;
    sync_ctx.conflict_ud = NULL;

    if (config.auto_sync) {
        run_sync(P5R_SYNC_AUTO, 0, message, sizeof(message));
    }

    for (;;) {
        uint64_t pressed;

        draw_menu(message);
        pressed = ui_wait(UI_ANY, -1);

        if (pressed & HidNpadButton_B) {
            break;
        }
        if (pressed & HidNpadButton_A) {
            run_sync(P5R_SYNC_AUTO, 1, message, sizeof(message));
        } else if (pressed & HidNpadButton_X) {
            run_sync(P5R_SYNC_UPLOAD, 1, message, sizeof(message));
        } else if (pressed & HidNpadButton_Y) {
            run_sync(P5R_SYNC_DOWNLOAD, 1, message, sizeof(message));
        }
    }

cleanup:
    p5r_savefs_unmount(&savefs);
    p5r_http_exit();
    socketExit();
    ui_exit();
    return exit_code;
}
