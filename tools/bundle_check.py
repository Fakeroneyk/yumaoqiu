"""Fail closed before testing a packaged executable. This assumes a trusted build manifest."""
import hashlib
import json
from pathlib import Path
import stat

REQUIRED = {'RallyLens.exe','core/RallyCore.exe','WebView2Loader.dll',
            'Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll'}


def unique(fields):
    obj = dict(fields)
    if len(obj) != len(fields):
        raise ValueError('Duplicate bundle field')
    return obj


def regular(path):
    info = path.lstat()
    if getattr(info,'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or path.is_symlink():
        raise ValueError('Linked bundle entry')
    if stat.S_ISDIR(info.st_mode):
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Unexpected file type')
    return True


def verify_bundle(bundle, expected=None):
    if regular(bundle):
        raise ValueError('Invalid bundle root')
    paths = {}
    folders = set()
    directories = [bundle]
    while directories:
        for p in directories.pop().iterdir():
            if regular(p):
                paths[p.relative_to(bundle).as_posix()] = p
            else:
                folders.add(p)
                directories.append(p)
    if not (REQUIRED | {'bundle.json'}) <= paths.keys():
        raise ValueError('Missing runtime')
    data = paths.pop('bundle.json').read_bytes()
    meta = json.loads(data,object_pairs_hook=unique)
    if (meta['build'] != bundle.name or not isinstance(meta['files'],dict)
            or meta['files'].keys() != paths.keys() or expected is not None and meta != expected):
        raise ValueError('Bundle membership or manifest changed')
    expected = {parent for path in paths.values() for parent in path.relative_to(bundle).parents
                if parent.parts}
    if {p.relative_to(bundle) for p in folders} != expected:
        raise ValueError('Unexpected bundle directory')
    for key,path in paths.items():
        with path.open('rb') as source:
            if hashlib.file_digest(source,'sha256').hexdigest() != meta['files'][key]:
                raise ValueError('Bundle file digest mismatch')
    return meta
