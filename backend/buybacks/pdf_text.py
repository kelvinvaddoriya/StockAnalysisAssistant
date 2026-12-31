"""Bound PDF parsing outside the server process. Input/output are plain bytes."""
import io
import sys

if __name__ == '__main__':
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (6, 6))
    if sys.platform.startswith('linux'):
        resource.setrlimit(resource.RLIMIT_AS, (192 << 20, 192 << 20))
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(sys.stdin.buffer.read(5 << 20)))
    output = ' '.join(page.extract_text() for page in reader.pages[:24])
    sys.stdout.buffer.write(output[:150000].encode())
