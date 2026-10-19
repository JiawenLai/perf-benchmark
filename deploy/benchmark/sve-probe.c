/* Exit 132 only when the guest advertises SVE or SVE2 and CNTB faults.
   An honest CPU without those bits must keep OpenSSL's other ARM dispatch. */
#include <setjmp.h>
#include <signal.h>
#include <string.h>
#include <sys/auxv.h>

static sigjmp_buf jump_buffer;

static void on_sigill(int signal_number) {
    (void)signal_number;
    siglongjmp(jump_buffer, 1);
}

int main(void) {
    struct sigaction action;
    memset(&action, 0, sizeof action);
    sigemptyset(&action.sa_mask);
    action.sa_handler = on_sigill;
    if (sigaction(SIGILL, &action, 0) != 0) {
        return 2;
    }
    if ((getauxval(AT_HWCAP) & HWCAP_SVE) == 0 && (getauxval(AT_HWCAP2) & HWCAP2_SVE2) == 0) {
        return 0;
    }
    if (sigsetjmp(jump_buffer, 1) != 0) {
        return 132;
    }
    /* cntb x0 — .inst keeps the rest of main on the baseline architecture. */
    __asm__ volatile(".inst 0x0420e400" ::: "x0");
    return 0;
}
