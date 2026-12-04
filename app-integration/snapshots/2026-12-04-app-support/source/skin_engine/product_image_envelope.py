"""Pure product JPEG boundary checks; no TEST transport, API key or persistence."""

class PhotoIdentityError(ValueError):
    pass

def validate_jpeg(data, rules):
    """Check transport envelope/dimensions and reject metadata; not a decoder.

Caller must crop/re-encode and review product-only content before transmission.
These byte checks cannot detect a face, hand, or background in image pixels.
"""
    if not isinstance(data, bytes) or not 4 <= len(data) <= rules['maximum_image_bytes']:
        raise PhotoIdentityError('invalid_image_size')
    if not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        raise PhotoIdentityError('jpeg_required')
    i, dimensions = 2, None
    try:
        while i < len(data)-2:
            if data[i] != 255:
                raise ValueError()
            while data[i] == 255:
                i += 1
            marker = data[i]; i += 1
            length = int.from_bytes(data[i:i+2], 'big')
            if length < 2 or i+length > len(data):
                raise ValueError()
            segment = data[i+2:i+length]
            # Reject all APP1/COM, including EXIF/XMP/location/comments.
            if marker in (0xe1, 0xfe):
                raise PhotoIdentityError('image_metadata_not_allowed')
            if marker in (0xc0, 0xc2):
                if dimensions is not None or len(segment) < 6 or segment[0] != 8 or segment[5] != 3:
                    raise ValueError()
                height, width = int.from_bytes(segment[1:3], 'big'), int.from_bytes(segment[3:5], 'big')
                if not 1 <= width <= rules['maximum_image_edge'] or not 1 <= height <= rules['maximum_image_edge']:
                    raise PhotoIdentityError('image_dimensions_not_allowed')
                dimensions = (width, height)
            if marker == 0xda:
                if dimensions is None:
                    raise ValueError()
                return dimensions
            i += length
    except (IndexError, ValueError) as exc:
        if isinstance(exc, PhotoIdentityError):
            raise
    raise PhotoIdentityError('invalid_jpeg_envelope')
