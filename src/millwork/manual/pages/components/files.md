---
title: Files
order: 7
description: Uploads, file cards, images, PDFs and downloads.
---

# Files

Files belong to the session. An upload becomes a `mw.FileRef` with an
id, a name, a size and a type, and `ref.path` is where the bytes are on
the server, for `ref.path.read_bytes()` or a library that takes a path.
The bytes live for as long as the session does and travel to the browser
over the session's own socket, so a file has no URL and needs no signing.
A file that someone chose in a form or attached in a chat and never sent
is the exception. It goes when its form or chat is no longer on the
page, or when they go to another page. One in the header, a sidebar or an
assistant stays, as those go with every page.

`ref.name` is the name the file had, with a `_` for what a name cannot
hold on some system, such as `/` and `:`. It is still a person's text, and
can hold a quote, a `$` or a `;`, so an app passes it to a command or a
statement as a value of its own. The file at `ref.path` goes by the id.

## FileUpload
<!-- keywords: upload, dropzone, attach, drag and drop -->

`ui.FileUpload` is a drop zone, or a button with `dropzone=False`.
`accept` lists extensions, `multiple` and `max_files` allow more than one,
and `max_size_mb` caps each. `on_upload` receives the `FileRef`s, and
`on_reject` receives a `ui.RejectedFile`, with the `name` and the
`reason`, for a file that was refused. A reason the framework gives is one of the theme's strings that start with
`file_`, or `disconnected` when the connection dropped mid-upload.

Of more files than `max_files` chosen at once, the first ones are
taken. The zone names the others, and `on_reject` gets each of them. A
zone without `multiple` takes the first of the files dropped on it in
the same way. A file field of a form and the attachments of a chat
message name the files past their own `max_files` as well.

An upload belongs to the page it was chosen on. It stops when the person
goes to another page before it is done, and nothing of it is kept. The
same page with another query is no other page. A dialog that opens for one
record after another is on one page all the while, so an upload in it takes
the record in its key, as in `key=f"files-{order.id}"`. A file that is
still on its way as the dialog goes on to the next record is then given to
no handler, where it would have been put with that next record.

A session holds 200 MB of files unless the app says otherwise, and a
file may be 50 MB by default, so ten large files do not fit in one
session.
`mw.Files(max_session_mb=...)`, given to the app as `files=`, sets the
room a session has. [App options](/running/app-options) shows it.

A file has to start as what its extension says. A PDF, a picture or an
Office file starts the way its format does, and a text file such as a
`.csv` starts with text. An Office file with a password is refused, with a
reason that says so. Text is taken in any encoding, so the app
decodes `ref.path.read_bytes()` the way the file was saved. A
spreadsheet's CSV export is often `cp1252`.

```python live
from pydantic import BaseModel


class Uploads(BaseModel):
    files: list = []


async def uploaded(s, refs):
    s.state.uploads.files.extend(refs)


def example(s):
    st = s.state.uploads
    return ui.Stack(
        ui.FileUpload(
            accept=[".txt", ".md", ".png", ".pdf"],
            multiple=True,
            max_files=3,
            max_size_mb=5,
            on_upload=uploaded,
            on_reject=lambda s, r: s.toast(f"{r.name}: {r.reason}", tone="warning"),
        ),
        *(ui.FileCard(file=f, key=f.id) for f in st.files),
        gap=3,
    )
```

## FileCard

`ui.FileCard` shows a file with its size and kind, an optional `meta` line,
a `status` and `actions`. Given a `FileRef`, Open shows the bytes in a new
tab when they are a PDF, a picture that is no SVG, plain text, Markdown,
sound or film, and saves any other file. A session file in a chat
message opens and saves by the same rule. Given a `url`, it links there. With `on_click` the card is a target,
by pointer and by keyboard, and Open and the actions stay their own.

```python live
from pydantic import BaseModel


class Held(BaseModel):
    ref: object = None


def example(s):
    st = s.state.held
    if st.ref is None:
        st.ref = s.files.add("Notes for the pilot.\n", name="notes.txt")
    return ui.Stack(
        ui.FileCard(
            file=st.ref,
            meta="added just now",
            actions=[ui.MenuItem(id="remove", label="Remove", icon="trash-2", destructive=True)],
            on_action=lambda s, a: s.toast(f"{a} requested"),
        ),
        ui.FileCard(
            name="report.pdf", size=482_000, kind="pdf", status="loading", meta="converting"
        ),
        ui.FileCard(
            name="broken.csv", size=12, kind="text", status="error", meta="could not parse"
        ),
        gap=2,
    )
```

## Image and Pdf
<!-- keywords: picture, preview, viewer -->

`ui.Image` and `ui.Pdf` take a `FileRef` or an outside URL. An image has
a `size` and a `fit`, and with `on_click` it is a target that takes focus
and answers Enter and Space. A PDF has a `page` and a `height`, and a
`FileRef` that is no PDF leaves its frame empty. The browser's own
viewer shows the PDF, so a form or a link inside it looks like part of the
app. Show files the app made or the person uploaded themselves, and keep
documents from strangers out of it. A browser that cannot show a PDF
inside a page, which some phone browsers cannot, shows an empty frame, so
an app that is used on phones puts a `ui.FileCard` or a `ui.Download`
next to the PDF.

```python live
import struct, zlib

from pydantic import BaseModel


def png(w=48, h=48, rgb=(10, 126, 164)) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


class Pic(BaseModel):
    ref: object = None


def example(s):
    st = s.state.pic
    if st.ref is None:
        st.ref = s.files.add(png(), name="square.png")
    return ui.Row(
        ui.Image(src=st.ref, alt="A teal square", size="sm"),
        ui.Image(
            src="https://picsum.photos/seed/millwork/160/96",
            alt="An outside image",
            size="sm",
            fit="cover",
        ),
        gap=4,
    )
```

A PDF the session holds shows the same way, from its bytes.

```python live
from pydantic import BaseModel


def tiny_pdf(text: str) -> bytes:
    stream = f"BT /F1 24 Tf 40 120 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 320 180] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out

class Doc(BaseModel):
    ref: object = None

def example(s):
    st = s.state.doc
    if st.ref is None:
        st.ref = s.files.add(tiny_pdf("Hello from millwork"), name="hello.pdf")
    return ui.Pdf(src=st.ref, height="14rem")
```

## Download
<!-- keywords: export, save, csv -->

`ui.Download` is a button that saves a file. `content` is bytes, text, a
path, a callable that makes any of those on click, or a `FileRef`, which
saves straight away without a round trip. The callable takes no
arguments and reads the session with `mw.session()`. It may be async,
for content that is read from a database when it is asked for.
It takes the `variant` and the `size` of a Button.
`s.download(filename, content)` does the same from a handler, without a
button, and a handler awaits what an async function makes before it
hands it over.

Bytes, text and a path, given as they are or made by a callable, become
a copy for the download, which counts against the session's storage
until the tab has it and is then forgotten. A `FileRef` is a file the session already holds, and it stays.

```python live
def report() -> str:
    return "name,score\nAda,0.92\nGrace,0.88\n"


ui.Row(
    ui.Download("Text", filename="hello.txt", content="Hello from millwork.\n"),
    ui.Download(
        "Made on click", filename="report.csv", content=report, mime="text/csv", variant="primary"
    ),
    ui.Button(
        "From a handler",
        variant="outline",
        icon="download",
        on_click=lambda s, _: s.download("pushed.txt", "Sent by a handler.\n"),
    ),
    gap=2,
    wrap=True,
)
```
