"""Small browser-captured JPEG thumbnails accepted on video publication forms."""
import base64
import binascii

from journey_api.errors import ApiError


def video_poster(value):
    if isinstance(value, str) and value.startswith('data:image/jpeg;base64,') and len(value) <= 128000:
        try:
            image = base64.b64decode(value.split(',', 1)[1], validate=True)
            if image.startswith(b'\xff\xd8\xff') and image.endswith(b'\xff\xd9'):
                return value
        except (ValueError, binascii.Error):
            pass
    raise ApiError(422, 'INVALID_VIDEO_POSTER', '请重新截取 JPEG 格式的视频封面。')
