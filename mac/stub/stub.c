/* Reel Studio's native starter.
 * macOS looks at an app's main program to decide whether it needs Rosetta. A bash script gives it
 * nothing to go on, so on Apple Silicon Macs without Rosetta it asked to install it. This tiny
 * universal (arm64 + x86_64) program just runs launcher.sh next to it with the Mac's own bash. */
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    char path[PATH_MAX], real[PATH_MAX], script[PATH_MAX];
    uint32_t size = sizeof(path);
    if (_NSGetExecutablePath(path, &size) != 0) return 1;
    if (!realpath(path, real)) strncpy(real, path, sizeof(real) - 1);
    char *slash = strrchr(real, '/');
    if (!slash) return 1;
    *slash = '\0';
    snprintf(script, sizeof(script), "%s/launcher.sh", real);

    char **args = calloc((size_t)argc + 2, sizeof(char *));
    if (!args) return 1;
    args[0] = "/bin/bash";
    args[1] = script;
    for (int i = 1; i < argc; i++) args[i + 1] = argv[i];
    execv("/bin/bash", args);
    perror("Reel Studio: couldn't start launcher.sh");
    return 1;
}
