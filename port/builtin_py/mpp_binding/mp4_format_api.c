/* Copyright (c) 2023, Canaan Bright Sight Co., Ltd
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are met:
 * 1. Redistributions of source code must retain the above copyright
 * notice, this list of conditions and the following disclaimer.
 * 2. Redistributions in binary form must reproduce the above copyright
 * notice, this list of conditions and the following disclaimer in the
 * documentation and/or other materials provided with the distribution.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND
 * CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES,
 * INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF
 * MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
 * DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR
 * CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
 * SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING,
 * BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
 * SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
 * INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY,
 * WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING
 * NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 * OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <errno.h>
#include "py/runtime.h"
#include "py/obj.h"
#include "mp4_format.h"

#define FUNC_IMPL
#define FUNC_FILE "mp4_format_func_def.h"
#include "func_def.h"

STATIC mp_obj_t _kd_mp4_seek(mp_obj_t handle_obj, mp_obj_t timestamp_us_obj) {
    KD_HANDLE handle = (KD_HANDLE)(uintptr_t)mp_obj_get_int(handle_obj);
    mp_int_t timestamp_us = mp_obj_get_int(timestamp_us_obj);
    if (timestamp_us < 0) {
        mp_raise_ValueError(MP_ERROR_TEXT("timestamp must be nonnegative"));
    }
    return mp_obj_new_int(kd_mp4_seek(handle, (uint64_t)timestamp_us));
}
STATIC MP_DEFINE_CONST_FUN_OBJ_2(kd_mp4_seek_obj, _kd_mp4_seek);

STATIC const mp_rom_map_elem_t mp4_format_api_locals_dict_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_mp4_format_api) },
    { MP_ROM_QSTR(MP_QSTR_kd_mp4_seek), MP_ROM_PTR(&kd_mp4_seek_obj) },
#define FUNC_ADD
#define FUNC_FILE "mp4_format_func_def.h"
#include "func_def.h"
};
STATIC MP_DEFINE_CONST_DICT(mp4_format_api_locals_dict, mp4_format_api_locals_dict_table);

const mp_obj_module_t mp_module_mp4_format_api = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&mp4_format_api_locals_dict,
};
