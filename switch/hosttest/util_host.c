/* Host implementations of the two util functions netcheck needs. */
#include "util.h"

#include <sys/stat.h>
#include <time.h>

int64_t p5r_now(void)
{
    return (int64_t)time(NULL);
}

int p5r_file_exists(const char *path)
{
    struct stat info;
    return stat(path, &info) == 0 && S_ISREG(info.st_mode);
}
