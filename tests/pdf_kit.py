"""PDFs made by hand for the tests of a PDF attached to a chat (WP-253): no file from outside. `pdf` writes the bytes
itself, its cross-reference table counted here; `locked` asks pypdf for a copy with a password."""
import base64
import io

HERON = 'The heron on page one is grey.'
KETTLE = 'The kettle on page two holds 3 litres.'
# Begins as a PDF and ends in the middle of its first object: no page can be read.
BROKEN = b'%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R'


def pdf(*pages):
    """A PDF of a page for each of `pages`' words."""
    pages = pages or (HERON,)
    count = len(pages)
    kids = ' '.join(f'{3 + 2 * index} 0 R' for index in range(count))
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>',
               f'<< /Type /Pages /Kids [{kids}] /Count {count} >>'.encode('ascii')]
    font = 3 + 2 * count
    for index, words in enumerate(pages):
        stream = f'BT /F1 18 Tf 72 720 Td ({words}) Tj ET'.encode('ascii')
        objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + 2 * index} 0 R '
                       f'/Resources << /Font << /F1 {font} 0 R >> >> >>'.encode('ascii'))
        objects.append(b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream')
    objects.append(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
    data, offsets = b'%PDF-1.4\n', []
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += b'%d 0 obj\n' % number + body + b'\nendobj\n'
    table = len(data)
    data += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1)
    data += b''.join(b'%010d 00000 n \n' % offset for offset in offsets)
    return data + b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objects) + 1, table)


TWO_PAGES = pdf(HERON, KETTLE)


def locked(data=TWO_PAGES):
    """`data` again with a password, by pypdf (RC4, which needs nothing more)."""
    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter()
    for page in PdfReader(io.BytesIO(data)).pages:
        writer.add_page(page)
    writer.encrypt('secret', algorithm='RC4-128')
    made = io.BytesIO()
    writer.write(made)
    return made.getvalue()


def encoded(data=TWO_PAGES):
    """`data` as base64, as a composer holds it."""
    return base64.b64encode(data).decode('ascii')
