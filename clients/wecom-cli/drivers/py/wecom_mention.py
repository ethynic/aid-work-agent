
"""Encode and verify the WeWork Message format using the local client's plain-text shell."""

import base64
import importlib.util
import json
import re
import sys
from pathlib import Path


def _history_parser():
    spec = importlib.util.spec_from_file_location('wecom_localdb', Path(__file__).with_name('wecom_localdb.py'))
    parser = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(parser)
    return parser


history = _history_parser()


def _read_archive(data):
    header = re.match(rb'^(22 serialization::archive [0-9]+ 0 0 1 0 )([0-9]{1,6}) ', data)
    if not header:
        raise ValueError('unsupported archive')
    end = header.end() + int(header[2])
    if data[end:] != b'\n':
        raise ValueError('archive length mismatch')
    fields, complete = history._history_fields(data[header.end():end])
    body = [value for field, wire, value in fields if (field, wire) == (8, 2)]
    if not complete or len(body) != 1:
        raise ValueError('invalid archive body')
    return header[1], fields, body[0]


def _varint(value):
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def _field(number, wire, value):
    tag = _varint((number << 3) | wire)
    if wire == 0:
        return tag + _varint(value)
    if wire == 2:
        return tag + _varint(len(value)) + value
    if wire in (1, 5):
        return tag + value
    raise ValueError('unsupported field')


def _parts(body):
    parts, complete = history._history_content(body, 2, {'text': None, 'trusted': False})
    if not complete:
        raise ValueError('incomplete content')
    return parts


def build(archive, seed, members, text):
    prefix, fields, original = _read_archive(archive)
    if _parts(original) != [seed]:
        raise ValueError('seed did not match the plain draft')
    body = bytearray()
    for member in members:
        identity = _field(1, 0, int(member['user_id'])) + _field(2, 2, member['name'].encode('utf-8'))
        body.extend(_field(1, 2, _field(1, 0, 5) + _field(2, 2, identity)))
    body.extend(_field(1, 2, _field(1, 0, 0) + _field(2, 2, _field(1, 2, text.encode('utf-8')))))
    payload = b''.join(_field(number, wire, bytes(body) if (number, wire) == (8, 2) else value)
                       for number, wire, value in fields)
    return prefix + str(len(payload)).encode('ascii') + b' ' + payload + b'\n'


def _newlines(text):
    return text.replace('\r\n', '\n').replace('\r', '\n')


def verification_result(archive, members, text):
    parts = _parts(_read_archive(archive)[2])
    # WeCom may replace directory names with group aliases on paste.
    if len(parts) != len(members) + 1 or not all(
            isinstance(part, dict) and part['kind'] == 'user' and part['user_id'] == member['user_id']
            for part, member in zip(parts[:-1], members)):
        return 'member_mismatch'
    if not isinstance(parts[-1], str) or _newlines(parts[-1]) != _newlines(text):
        return 'body_mismatch'
    return 'verified'


def verify(archive, members, text):
    return verification_result(archive, members, text) == 'verified'


def main():
    """Use an ASCII stdin envelope so Windows PowerShell cannot alter Unicode payloads."""
    request = json.loads(base64.b64decode(sys.stdin.buffer.read(), validate=False))
    archive = base64.b64decode(request['archive'], validate=True)
    members, text = request['members'], request['text']
    if request['action'] == 'build':
        encoded = build(archive, request['seed'], members, text)
        if not verify(encoded, members, text):
            raise ValueError('encoded content failed verification')
        print(base64.b64encode(encoded).decode('ascii'))
    elif request['action'] == 'verify':
        print(verification_result(archive, members, text))
    else:
        raise ValueError('unknown request')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, TypeError, OverflowError):
        # IDs, names, source archive and body must never leave through diagnostics.
        sys.exit('WeWork Message could not be encoded or verified')
