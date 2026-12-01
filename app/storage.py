"""Where listing photos live.

Production stores them in a private Google Cloud Storage bucket (GCS_BUCKET).
The bucket is never public: every photo is served through a Flask route that
checks the viewer may see that listing first, so removed listings stay hidden.

Without GCS_BUCKET (local development without Google credentials) photos go to
a folder in instance/, and tests use an in-memory store, so neither needs Google.
"""
import os
import uuid

from flask import current_app


class StorageError(Exception):
    """The photo couldn't be saved or read."""


def new_object_name(prefix):
    # Random names, so nobody can guess another photo's name.
    return f"{prefix}/{uuid.uuid4().hex}"


class GCSStorage:
    def __init__(self, bucket_name):
        self.bucket_name = bucket_name
        self._bucket = None

    @property
    def bucket(self):
        if self._bucket is None:
            # Imported here so tests and local development don't need the library loaded.
            from google.cloud import storage

            # Credentials come from Cloud Run's service account in production and
            # from `gcloud auth application-default login` on a laptop.
            self._bucket = storage.Client().bucket(self.bucket_name)
        return self._bucket

    def save(self, name, data, mimetype):
        try:
            self.bucket.blob(name).upload_from_string(data, content_type=mimetype)
        except Exception as e:  # network, permissions, quota
            raise StorageError(f"Couldn't upload {name}: {e}") from e

    def load(self, name):
        try:
            return self.bucket.blob(name).download_as_bytes()
        except Exception as e:
            raise StorageError(f"Couldn't read {name}: {e}") from e

    def delete(self, name):
        try:
            self.bucket.blob(name).delete()
        except Exception as e:  # already gone, or a passing error; the database row is what matters
            current_app.logger.warning("Couldn't delete photo %s: %s", name, e)


class FolderStorage:
    """Local development only. Cloud Run's disk is wiped on every deploy."""

    def __init__(self, root):
        self.root = root

    def _path(self, name):
        return os.path.join(self.root, *name.split("/"))

    def save(self, name, data, mimetype):
        os.makedirs(os.path.dirname(self._path(name)), exist_ok=True)
        with open(self._path(name), "wb") as f:
            f.write(data)

    def load(self, name):
        try:
            with open(self._path(name), "rb") as f:
                return f.read()
        except OSError as e:
            raise StorageError(str(e)) from e

    def delete(self, name):
        try:
            os.remove(self._path(name))
        except OSError:
            pass


class MemoryStorage:
    """For tests."""

    def __init__(self):
        self.objects = {}

    def save(self, name, data, mimetype):
        self.objects[name] = (data, mimetype)

    def load(self, name):
        if name not in self.objects:
            raise StorageError(f"No object {name}")
        return self.objects[name][0]

    def delete(self, name):
        self.objects.pop(name, None)


def init_storage(app, on_cloud_run=False):
    if app.config.get("TESTING"):
        backend = MemoryStorage()
    elif app.config.get("GCS_BUCKET"):
        backend = GCSStorage(app.config["GCS_BUCKET"])
    elif on_cloud_run:
        # Saving to Cloud Run's disk would lose every photo on the next deploy.
        raise RuntimeError("GCS_BUCKET is not set. Refusing to store photos on Cloud Run's temporary disk.")
    else:
        backend = FolderStorage(os.path.join(app.instance_path, "photos"))
    app.extensions["photo_storage"] = backend


def photos():
    return current_app.extensions["photo_storage"]
