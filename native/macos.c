#include <mach-o/dyld.h>
#include <stdlib.h>
#include <limits.h>
#include <unistd.h>
#include <stdio.h>
#include <libgen.h>
int main(int argc,char** argv){
    char path[PATH_MAX], exe[PATH_MAX];
    uint32_t n=sizeof(path);
    if(_NSGetExecutablePath(path,&n)!=0)return 1;
    if(snprintf(exe,sizeof(exe),"%s/../Resources/Samgai",dirname(path))>=sizeof(exe))return 1;
    argv[0]=exe;
    execv(exe,argv);
    return 1;
}
