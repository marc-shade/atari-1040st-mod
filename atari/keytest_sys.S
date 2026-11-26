| keytest_sys.S: the AES stubs of KEYTEST.PRG (keytest.c): aes.S without crt0.S's GEMDOS/XBIOS stubs, which
| KEYTEST already has from its own start code crt0.S.
#define AES_ONLY
#include "aes.S"
