"""Photo uploads shared by listings, messages, and reports.

Every photo is checked by its bytes, uploaded to photo storage under a random
name, and served back only through a route that checks permissions first.
"""
from flask import Response, abort, current_app

from app import db
from app.storage import StorageError, new_object_name, photos

BAD_IMAGE = "{name} isn't a valid JPG, PNG, or WebP image."
UPLOAD_FAILED = "Couldn't save your photos right now. Please try again."

# Check the file's first bytes, not just its name, so a renamed file can't pass as a photo.
IMAGE_SIGNATURES = {
    b"\xff\xd8\xff": "image/jpeg",
    b"\x89PNG\r\n\x1a\n": "image/png",
}


def read_image(file_storage):
    data = file_storage.read()
    for signature, mimetype in IMAGE_SIGNATURES.items():
        if data.startswith(signature):
            return data, mimetype
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return data, "image/webp"
    return None, None


def read_uploads(field):
    """Check every file in a file field. Returns [(data, mimetype)], or None after adding a field error."""
    uploads = field.data if isinstance(field.data, list) else [field.data]
    images = []
    for upload in uploads:
        if not upload:  # no file chosen
            continue
        data, mimetype = read_image(upload)
        if data is None:
            field.errors.append(BAD_IMAGE.format(name=upload.filename or "That file"))
            return None
        images.append((data, mimetype))
    return images


def upload_images(images, prefix):
    """Upload [(data, mimetype)] and return [(object name, mimetype)].

    If any upload fails, the ones already uploaded are deleted and StorageError is raised.
    """
    uploaded = []
    try:
        for data, mimetype in images:
            name = new_object_name(prefix)
            photos().save(name, data, mimetype)
            uploaded.append((name, mimetype))
    except StorageError:
        delete_objects(name for name, _ in uploaded)
        raise
    return uploaded


def delete_objects(names):
    for name in names:
        photos().delete(name)


def commit_or_delete(names):
    """Save to the database; if that fails, don't leave orphaned files in storage."""
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        delete_objects(names)
        raise


def image_response(data, mimetype):
    resp = Response(data, mimetype=mimetype)
    resp.headers["Cache-Control"] = "private, max-age=3600"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def serve_stored(object_name, mimetype):
    """Send a stored photo. Callers must check the viewer may see it first."""
    try:
        data = photos().load(object_name)
    except StorageError as e:
        current_app.logger.error("Couldn't load photo %s: %s", object_name, e)
        abort(404)
    return image_response(data, mimetype)
