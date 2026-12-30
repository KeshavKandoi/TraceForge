"""Reproduce ten additional library mechanisms with loopback-free, bounded controls."""
from contextlib import closing
from concurrent.futures import Future
from configparser import ConfigParser
import io
import asyncio
import lzma
import tarfile
import sqlite3
import queue
import threading
import ipaddress
import xml.etree.ElementTree as xml


def controls():
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE orders (id integer primary key)")
        database.execute("INSERT INTO orders VALUES (1)")
        yield "db.duplicate_write", lambda:database.execute("INSERT INTO orders VALUES (1)"), lambda:database.execute(
            "INSERT INTO orders VALUES (2)").rowcount==1

    def channel(pressure):
        pending = queue.Queue(maxsize=1)
        pending.put(1)
        if not pressure:
            pending.get()
        pending.put_nowait(2)
        return pending.get()==2

    def async_channel(pressure):
        pending = asyncio.Queue(maxsize=1)
        pending.put_nowait("start")
        if not pressure:
            pending.get_nowait()
        pending.put_nowait("next")
        return pending.get_nowait()=="next"

    def gate(abort):
        barrier=threading.Barrier(1,timeout=.05)
        if abort:
            barrier.abort()
        return barrier.wait()==0

    def finalize(duplicate):
        outcome = Future()
        outcome.set_result(9)
        if duplicate:
            outcome.set_result(10)
        return outcome.result()==9

    with io.BytesIO() as buffer:
        with tarfile.open(mode="w",fileobj=buffer) as archive:
            archive.addfile(tarfile.TarInfo("empty"))
        def names(data):
            with tarfile.open(fileobj=io.BytesIO(data),mode="r:") as archive:
                return archive.getnames()
        yield "archive.tar_header",lambda:names(b"incomplete"),lambda:names(buffer.getvalue())==["empty"]
    yield "runtime.producer_backlog",lambda:channel(True),lambda:channel(False)
    yield "async.producer_backlog",lambda:async_channel(True),lambda:async_channel(False)
    yield "runtime.aborted_barrier",lambda:gate(True),lambda:gate(False)
    yield "runtime.double_completion",lambda:finalize(True),lambda:finalize(False)
    yield "archive.xz_decode",lambda:lzma.decompress(b"broken header"),lambda:lzma.decompress(lzma.compress(b"pass"))==b"pass"
    yield "network.prefix_format",lambda:ipaddress.IPv4Network("127.0.0.0/44"),lambda:ipaddress.IPv4Network("127.0.0.0/8").prefixlen==8
    yield "xml.element_mismatch",lambda:xml.fromstring("<x></y>"),lambda:xml.fromstring("<x/>").tag=="x"
    yield "config.duplicate_section",lambda:ConfigParser().read_string("[a]\\n[a]".replace("\\n","\n")),lambda:ConfigParser().read_string("[a]") is None
