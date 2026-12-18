"""Disposable stdio/SQLite packaging harness. No application commands or user profiles."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

LIMIT = 4096


def parse(raw):
    if not raw.endswith(b'\n') or len(raw)>LIMIT:
        raise ValueError('bound')

    def unique(pairs):
        obj = dict(pairs)
        if len(pairs)!=len(obj):
            raise ValueError('duplicate')
        return obj

    request = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
    if type(request) is not dict or set(request) != {'n','cmd','payload'}:
        raise ValueError('schema')
    key,cmd,payload = request['n'],request['cmd'],request['payload']
    if type(key) is not int or not 0 < key <= 999 or cmd not in ('store','read') or type(payload) is not str:
        raise ValueError('fields')
    if len(payload.encode('utf-8')) > 128 or (cmd=='read' and payload):
        raise ValueError('payload')
    return key,cmd,payload


def execute(db, raw):
    try:
        n,cmd,payload=parse(raw)
    except (ValueError,TypeError,RecursionError):
        return {'error':'invalid'}
    with db:
        old = db.execute('select digest from probe where id=?',(n,)).fetchone()
        if cmd=='store':
            digest=hashlib.sha256(payload.encode('utf-8')).hexdigest()
            if old and old[0]!=digest:
                return {'error':'conflict'}
            if not old:
                db.execute('insert into probe values (?,?)',(n,digest))
            return {'id':n, 'created':not old, 'digest':digest}
        return {'id':n, 'digest':old[0] if old else None}


def respond(obj):
    sys.stdout.buffer.write(json.dumps(obj, separators=(',',':')).encode('utf-8')+b'\n')
    sys.stdout.buffer.flush()


def main():
    if not getattr(sys,'frozen',False) or not Path('allow-scratch').is_file():
        raise SystemExit(2)
    if 'PROBE_SENTINEL' in os.environ:
        raise SystemExit(3)
    with sqlite3.connect('实验索引.sqlite') as db:
        db.execute('create table if not exists probe(id integer primary key, digest text not null)')
        respond({'runtime':sys.version.split()[0], 'sqlite':sqlite3.sqlite_version,'frozen':True})
        while raw:=sys.stdin.buffer.readline(LIMIT+1):
            if len(raw)>LIMIT:
                respond({'error':'oversize'})
                return 4
            respond(execute(db,raw))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
