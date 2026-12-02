#include "ui.h"

#include <stdarg.h>
#include <stdio.h>
#include <switch.h>

static PadState pad;

void ui_init(void)
{
    consoleInit(NULL);
    padConfigureInput(1, HidNpadStyleSet_NpadStandard);
    padInitializeDefault(&pad);
}

void ui_exit(void)
{
    consoleExit(NULL);
}

void ui_clear(void)
{
    consoleClear();
}

void ui_printf(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
}

void ui_update(void)
{
    consoleUpdate(NULL);
}

void ui_log(const char *line)
{
    printf("  %s\n", line);
    consoleUpdate(NULL);
}

uint64_t ui_wait(uint64_t mask, int seconds)
{
    long long frames = seconds < 0 ? -1 : (long long)seconds * 60;

    for (long long frame = 0; frames < 0 || frame < frames; frame++) {
        uint64_t pressed;
        padUpdate(&pad);
        pressed = padGetButtonsDown(&pad);
        if (pressed & mask) {
            return pressed & mask;
        }
        svcSleepThread(16666667ULL);
    }
    return 0;
}

int ui_choice(const char *title, const char *left, const char *right,
              const char *remote_info, const char *local_info, int default_right)
{
    int remaining = 30;

    for (;;) {
        uint64_t pressed;

        ui_clear();
        ui_printf("\n  %s\n", title);
        ui_printf("  ----------------------------------------\n\n");
        ui_printf("  A  %s\n", left);
        ui_printf("  B  %s\n\n", right);
        if (remote_info) {
            ui_printf("  PC      %s\n", remote_info);
        }
        if (local_info) {
            ui_printf("  Switch  %s\n", local_info);
        }
        ui_printf("\n  Choosing %s in %d s\n", default_right ? right : left,
                  remaining);
        ui_printf("  (+) cancel\n");
        ui_update();

        pressed = ui_wait(HidNpadButton_A | HidNpadButton_B | HidNpadButton_Plus,
                          1);
        if (pressed & HidNpadButton_A) {
            return 0;
        }
        if (pressed & HidNpadButton_B) {
            return 1;
        }
        if (pressed & HidNpadButton_Plus) {
            return -1;
        }
        if (--remaining <= 0) {
            return default_right ? 1 : 0;
        }
    }
}

void ui_error(const char *title, const char *message, const char *hint)
{
    ui_clear();
    ui_printf("\n  %s\n", title);
    ui_printf("  ========================================\n\n");
    ui_printf("%s\n", message);
    if (hint && hint[0]) {
        ui_printf("\n%s\n", hint);
    }
    ui_printf("\n  Press + to exit.\n");
    ui_update();
    ui_wait(HidNpadButton_Plus, -1);
}
