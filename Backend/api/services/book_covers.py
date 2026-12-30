from io import BytesIO
import warnings

from django.conf import settings
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework import serializers


SYSTEM_BOOK_COVERS = (
    {'key': 'sakura_night_n2', 'label': 'Sakura đêm N2'},
    {'key': 'fuji_sunrise', 'label': 'Phú Sĩ bình minh'},
    {'key': 'torii_sunset', 'label': 'Cổng Torii hoàng hôn'},
    {'key': 'washi_sakura', 'label': 'Giấy Washi hoa anh đào'},
)
SYSTEM_BOOK_COVER_KEYS = frozenset(item['key'] for item in SYSTEM_BOOK_COVERS)
ALLOWED_IMAGE_MIME_TYPES = {
    'JPEG': 'image/jpeg',
    'PNG': 'image/png',
    'WEBP': 'image/webp',
}


def validate_book_cover(uploaded):
    """Validate actual image bytes and return a normalized, safely named file."""
    if uploaded.size > settings.BOOK_COVER_MAX_BYTES:
        raise serializers.ValidationError('Ảnh bìa không được vượt quá giới hạn dung lượng.')

    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            image = Image.open(uploaded)
            image_format = image.format
            if image_format not in ALLOWED_IMAGE_MIME_TYPES:
                raise serializers.ValidationError('Ảnh bìa chỉ hỗ trợ JPEG, PNG hoặc WebP.')
            if uploaded.content_type != ALLOWED_IMAGE_MIME_TYPES[image_format]:
                raise serializers.ValidationError('MIME của ảnh bìa không khớp với nội dung tệp.')
            if image.width * image.height > settings.BOOK_COVER_MAX_PIXELS:
                raise serializers.ValidationError('Kích thước ảnh bìa quá lớn.')
            image.verify()

            uploaded.seek(0)
            image = Image.open(uploaded)
            image = ImageOps.exif_transpose(image)

        image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
        output_format = image_format
        if output_format == 'JPEG' and image.mode not in {'RGB', 'L'}:
            image = image.convert('RGB')
        output = BytesIO()
        image.save(output, format=output_format, quality=88, optimize=True)
        extension = {'JPEG': 'jpg', 'PNG': 'png', 'WEBP': 'webp'}[output_format]
        return ContentFile(output.getvalue(), name=f'cover.{extension}')
    except serializers.ValidationError:
        raise
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise serializers.ValidationError('Tệp ảnh bìa không hợp lệ.') from exc
    finally:
        try:
            uploaded.seek(0)
        except (AttributeError, OSError):
            pass
