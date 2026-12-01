/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Reuse the factory hour counter's SRAM writer and all-OFF gate.
 * The separate journal only programs erased halfwords. It never erases a
 * sector and never uses the OEM factory banks or the APP slot. */
#include "inventure_nozzle_offsets.h"

DECL_CONSTANT("INVENTURE_NOZZLE_OFFSETS_ABI", 1);
DECL_CONSTANT("INVENTURE_NOZZLE_OFFSETS_BASE", NOZZLE_OFFSETS_BASE);
static const struct nozzle_offsets_record *const offset_journal = (void *)NOZZLE_OFFSETS_BASE;
static struct nozzle_offsets stored_offsets;
static unsigned offset_next;
static uint32_t offset_identity;
static uint8_t offset_storage;

void
nozzle_offsets_init(void)
{
    uint32_t serial = 0;
    int hardware;
    if (!info_target_supported() || !info_read_identity(&serial, &hardware)
        || !serial || serial == 0xffffffffu) {
        offset_storage = 7;
        return;
    }
    const uint8_t *uid = (const void *)0x1fff7a10u;
    uint32_t crc = 0xffffffffu;
    for (unsigned i = 0; i < 12; i++)
        crc = info_crc_byte(crc, uid[i]);
    offset_identity = crc ^ serial;
    offset_storage = nozzle_offsets_scan(offset_journal, NOZZLE_OFFSETS_SLOTS,
                                          &stored_offsets, &offset_next) ? 0 : 4;
}
DECL_INIT(nozzle_offsets_init);

static void
nozzle_offsets_report(uint32_t token, uint8_t status)
{
    const struct nozzle_offsets *s = &stored_offsets;
    sendf("inventure_nozzle_offsets_state token=%u status=%c board_id=%u revision=%u flags=%c px=%i py=%i pz=%i ox=%i oy=%i",
          token, status, offset_identity, s->revision, s->flags,
          s->pad[0], s->pad[1], s->pad[2], s->oem[0], s->oem[1]);
}

void
command_inventure_nozzle_offsets_query(uint32_t *args)
{
    nozzle_offsets_report(args[0], offset_storage);
}
DECL_COMMAND_FLAGS(command_inventure_nozzle_offsets_query, HF_IN_SHUTDOWN,
                   "inventure_nozzle_offsets_query token=%u");

static int
nozzle_offsets_program(void *context, unsigned offset, uint16_t value)
{
    const struct nozzle_offsets_record *slot = context;
    return info_flash_hw(0, (uintptr_t)slot + offset, value, 0);
}

void
command_inventure_nozzle_offsets_write(uint32_t *args)
{
    uint32_t token = args[0];
    if (offset_storage) {
        nozzle_offsets_report(token, offset_storage);
        return;
    }
    struct nozzle_offsets wanted = {
        stored_offsets.revision + 1u, args[3],
        {(int32_t)args[4], (int32_t)args[5], (int32_t)args[6]},
        {(int32_t)args[7], (int32_t)args[8]},
    };
    if (args[1] != offset_identity || args[2] != stored_offsets.revision
        || !nozzle_offsets_valid(&wanted)) {
        nozzle_offsets_report(token, 3);
        return;
    }
    if (wanted.flags == stored_offsets.flags
        && !memcmp(wanted.pad, stored_offsets.pad, sizeof(wanted.pad))
        && !memcmp(wanted.oem, stored_offsets.oem, sizeof(wanted.oem))) {
        nozzle_offsets_report(token, 0);
        return;
    }
    if (offset_next == NOZZLE_OFFSETS_SLOTS) {
        nozzle_offsets_report(token, 8);
        return;
    }
    struct info_flash_context flash;
    if (info_request.active || !info_begin(&flash)) {
        nozzle_offsets_report(token, 2);
        return;
    }
    const struct nozzle_offsets_record *slot = offset_journal + offset_next;
    int ok = nozzle_offsets_append(slot, &wanted, nozzle_offsets_program, (void *)slot);
    info_end(&flash);
    if (ok) {
        stored_offsets = wanted;
        offset_next++;
    } else {
        nozzle_offsets_init();
    }
    nozzle_offsets_report(token, ok ? 0 : 4);
}
DECL_COMMAND(command_inventure_nozzle_offsets_write,
             "inventure_nozzle_offsets_write token=%u board_id=%u expected=%u flags=%c px=%i py=%i pz=%i ox=%i oy=%i");
