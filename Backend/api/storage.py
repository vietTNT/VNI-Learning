from django.conf import settings
from django.core.files.storage import FileSystemStorage, Storage, storages
from django.utils.deconstruct import deconstructible
import os


@deconstructible
class PrivateBookCoverStorage(Storage):
    """Use the private storage alias in production and local disk in development."""

    def _backend(self):
        if 'private_media' in settings.STORAGES:
            return storages['private_media']
        return FileSystemStorage(
            location=settings.PRIVATE_MEDIA_ROOT,
            base_url=None,
        )

    @property
    def base_location(self):
        return getattr(self._backend(), 'base_location', settings.PRIVATE_MEDIA_ROOT)

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    def open(self, name, mode='rb'):
        return self._backend().open(name, mode)

    def save(self, name, content, max_length=None):
        return self._backend().save(name, content, max_length=max_length)

    def delete(self, name):
        return self._backend().delete(name)

    def exists(self, name):
        return self._backend().exists(name)

    def listdir(self, path):
        return self._backend().listdir(path)

    def size(self, name):
        return self._backend().size(name)

    def path(self, name):
        return self._backend().path(name)

    def get_accessed_time(self, name):
        return self._backend().get_accessed_time(name)

    def get_created_time(self, name):
        return self._backend().get_created_time(name)

    def get_modified_time(self, name):
        return self._backend().get_modified_time(name)

    def url(self, name):
        raise ValueError('Private book covers do not have a public storage URL.')


private_book_cover_storage = PrivateBookCoverStorage()
