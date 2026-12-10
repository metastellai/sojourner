"""Build on Linux x86-64 with Python 3.10. Never execute the vendor binary."""
import dis
import hashlib
import json
import marshal
from pathlib import Path
import platform
import struct
import sys
from types import CodeType, FunctionType, SimpleNamespace
import zlib

import pico_b_hook as hook

MAGIC = b'MEI\014\013\012\013\016'
COOKIE = struct.Struct('!8sIIII64s')
RECORD = struct.Struct('!iIIIBB')
FACTORY_SHA = '3a094a007842d859ce95974d74fddf74714e1a49a9a75ca32e82fd6ce7b789fa'
HOOK_ENTRY = 'pyi_rth_cruzr_pico_b_split'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def archive(raw):
    end = raw.rindex(MAGIC)
    assert end + COOKIE.size <= len(raw)
    magic, length, toc_start, toc_size, version, library = COOKIE.unpack_from(raw, end)
    if magic != MAGIC or not 0 <= end + COOKIE.size - length <= end:
        raise ValueError('Unexpected PyInstaller cookie')
    origin = end + COOKIE.size - length
    toc = raw[origin+toc_start:origin+toc_start+toc_size]
    entries = []
    cursor = 0
    while cursor < len(toc):
        size, offset, packed, plain, compressed, kind = RECORD.unpack_from(toc, cursor)
        if size < RECORD.size + 1 or cursor + size > len(toc) or offset + packed > toc_start:
            raise ValueError('Malformed PyInstaller entry')
        name = toc[cursor+RECORD.size:cursor+size].split(b'\0', 1)[0].decode()
        entries.append((name, kind, compressed, plain, raw[origin+offset:origin+offset+packed]))
        cursor += size
    if len({item[0] for item in entries}) != len(entries):
        raise ValueError('Duplicate PyInstaller entry')
    return raw[:origin], version, library, entries, raw[end+COOKIE.size:]


def rebuild(prefix, version, library, entries):
    payload = bytearray()
    toc = bytearray()
    for name, kind, compressed, plain, data in entries:
        offset = len(payload)
        payload.extend(data)
        label = name.encode() + b'\0'
        size = (len(label) + RECORD.size + 15) & ~15
        toc.extend(RECORD.pack(size, offset, len(data), plain, compressed, kind))
        toc.extend(label.ljust(size - RECORD.size, b'\0'))
    cookie = COOKIE.pack(MAGIC, len(payload) + len(toc) + COOKIE.size,
                         len(payload), len(toc), version, library)
    return prefix + payload + toc + cookie


def relocate_sections(prefix, old_trailer, original_archive_end, delta):
    """Relocate the ELF section table attached after PyInstaller's cookie."""
    assert prefix[:6] == b'\x7fELF\x02\x01'
    hdr = bytearray(prefix)
    tail = bytearray(old_trailer)
    table, = struct.unpack_from('<Q', hdr, 40)
    size, count, string_index = struct.unpack_from('<HHH', hdr, 58)
    assert size == 64 and table >= original_archive_end
    table_local = table - original_archive_end
    assert table_local + count * size <= len(tail)
    strings = table_local + string_index*size
    names_offset, = struct.unpack_from('<Q', tail, strings+24)
    names_local = names_offset - original_archive_end
    assert names_local >= 0
    updates = []
    for i in range(count):
        at = table_local + i*size
        nameoff, = struct.unpack_from('<I',tail,at)
        name = tail[names_local+nameoff:].split(b'\0',1)[0]
        offset, length = struct.unpack_from('<QQ',tail,at+24)
        if name == b'pydata':
            assert offset == len(prefix) and offset + length == original_archive_end
            struct.pack_into('<Q',tail,at+32,length+delta)
            updates.append('pydata.sh_size')
        elif offset >= original_archive_end:
            assert name == b'.shstrtab'
            struct.pack_into('<Q',tail,at+24,offset+delta)
            updates.append('.shstrtab.sh_offset')
    assert sorted(updates)==['.shstrtab.sh_offset','pydata.sh_size']
    struct.pack_into('<Q', hdr, 40, table+delta)
    return bytes(hdr), bytes(tail)


def descend(code):
    yield code
    for child in code.co_consts:
        if isinstance(child, CodeType):
            yield from descend(child)


def vendor_methods(entries):
    _, _, compressed, _, payload = next(item for item in entries if item[1] == ord('z'))
    pyz = zlib.decompress(payload) if compressed else payload
    toc = dict(marshal.loads(pyz[struct.unpack_from('!I', pyz, 8)[0]:]))

    def module(name):
        _, offset, size = toc[name]
        return marshal.loads(zlib.decompress(pyz[offset:offset+size]))

    method, = (f for f in descend(module('pico')) if f.co_name == 'publish_joysticks')
    assert sha(method.co_code) == hook.PUBLISH_SHA256
    mt, = (f for f in descend(module('msg_type')) if f.co_name == 'MessageType')
    opcode = list(dis.get_instructions(mt))
    ix, = (i for i, x in enumerate(opcode) if x.opname == 'STORE_NAME'
           and x.argval == 'PICO_VR_JOYSTICKS')
    assert opcode[ix-1].argval == 302
    return method


def check_actual_publisher(method):
    """Execute the bytecode with fake SDK, vendor models and an in-memory sender."""
    import copy

    class Model(SimpleNamespace):
        def model_dump(self):
            return {key: val.model_dump() if isinstance(val, Model) else copy.deepcopy(val)
                    for key, val in vars(self).items()}

        def model_dump_json(self):
            return ''

    class Device:
        reads = 0
        value = True

        def get_B_button(self):
            self.reads += 1
            return self.value

        def __getattr__(self, name):
            if name in ('get_right_axis','get_left_axis'):
                return lambda: [.25, -.5]
            if 'trigger' in name or 'grip' in name:
                return lambda: .75
            return lambda: True

    class Publisher:
        tele_operation_enable = True

        def __init__(self):
            self.collection = 0
            self.y = 0
            self.wire = []

        def handle_collection_request(self):
            self.collection += 1

        def enable_operation_switch(self):
            self.y += 1
            return False

        def update_vr_button_state(self, state):
            pass

        def put_to_send(self, value):
            self.wire.append(value)

    device = Device()
    original = FunctionType(method, {'xrt':device,'Joystick':Model,'Message':Model,
                            'Joysticks':Model,'MessageType':SimpleNamespace(PICO_VR_JOYSTICKS=302),
                            'logger':SimpleNamespace(info=lambda text:None),
                            'msgpack':SimpleNamespace(dumps=copy.deepcopy)})
    original_source = Publisher()
    original(original_source)
    assert original_source.collection == original_source.y == device.reads == 1
    values = []
    wrapped = hook.wrap_publisher(original, values.append)
    guarded = Publisher()
    for level in (True, False):
        device.value = level
        wrapped(guarded)
    expected = original_source.wire[0]
    assert expected['message']['right']['b_button'] is True
    expected['message']['right']['b_button'] = False
    assert guarded.wire == [expected,expected] and guarded.y == 2 and guarded.collection == 0
    assert device.reads == 3 and values == [True,False]

    def disconnected(level):
        raise ConnectionRefusedError

    device.value = True
    sink_down = Publisher()
    hook.wrap_publisher(original, disconnected)(sink_down)
    assert sink_down.wire == [expected] and sink_down.collection == 0

    bad = Publisher()
    blocked = hook.wrap_publisher(original, disconnected)
    device.value = 'wrong-type'
    try:
        blocked(bad)
    except hook.InputContractError:
        pass
    else:
        raise AssertionError('Schema rejection was not raised')
    device.value = True
    blocked(bad)
    assert bad.wire == [] and bad.collection == 0
    return ['factory_method_single_right_b_read_and_edge_values',
            'factory_collection_branch_not_called',
            'non_b_fields_and_left_y_path_match_vendor',
            'recording_socket_outage_keeps_robot_b_false',
            'sdk_schema_failure_latches_joystick_publication_closed']


def main(factory, output):
    if sys.version_info[:2] != (3, 10) or platform.system() != 'Linux' or platform.machine() != 'x86_64':
        raise RuntimeError('Build requires Linux x86-64 Python 3.10')
    raw = factory.read_bytes()
    assert sha(raw) == FACTORY_SHA
    prefix, version, library, original, trailer = archive(raw)
    assert version == 310 and all(item[0] != HOOK_ENTRY for item in original)
    checks = check_actual_publisher(vendor_methods(original))
    sources = Path(__file__).resolve().parent
    lease = (sources/'input_lease.py').read_bytes()
    source = (sources/'pico_b_hook.py').read_bytes()
    hook_code = marshal.dumps(compile(lease+b'\n'+source+b'\ninstall()\n',
                                      'pyi_rth_cruzr_pico_b_split.py', 'exec'))
    new = (HOOK_ENTRY, ord('s'), 1, len(hook_code), zlib.compress(hook_code))
    index, = [i for i, item in enumerate(original) if item[:2] == ('main', ord('s'))]
    archive_end = len(raw)-len(trailer)
    body = rebuild(prefix, version, library, original[:index]+[new]+original[index:])
    delta = len(body)-archive_end
    shifted_prefix, shifted_trailer = relocate_sections(prefix,trailer,archive_end,delta)
    derived = shifted_prefix + body[len(prefix):] + shifted_trailer
    built_prefix, built_version, built_library, built, built_trailer = archive(derived)
    assert (built_version,built_library)==(version,library)
    assert relocate_sections(built_prefix,built_trailer,len(body),-delta)==(prefix,trailer)
    assert built[index] == new and built[:index] + built[index+1:] == original
    output.write_bytes(derived)
    output.chmod(0o755)
    receipt = {'factory_sha256':FACTORY_SHA,'derived_sha256':sha(derived),
               'elf_factory_prefix_sha256':sha(prefix),'inserted_entry':HOOK_ENTRY,
               'elf_metadata_relocation':['e_shoff','pydata.sh_size','.shstrtab.sh_offset'],
               'platform':platform.platform(),'python':platform.python_version(),
               'source_sha256':{'pico_b_hook.py':sha(source),'input_lease.py':sha(lease)},
               'unchanged_entries':[{'name':name,'kind':chr(kind),'compressed':bool(compressed),
                                     'unpacked_size':plain,'stored_sha256':sha(data)}
                                    for name,kind,compressed,plain,data in original],
               'checks':checks}
    print(json.dumps(receipt,indent=2))


if __name__ == '__main__':
    main(*map(Path, sys.argv[1:]))
