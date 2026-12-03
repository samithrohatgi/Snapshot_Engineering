import logging
import time

import boto3
from boto3.exceptions import S3UploadFailedError
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
)

from .photo_store import PhotoStore


class BatchUploader:
    def __init__(self, batch: PhotoStore, bucket: str):
        self.batch = batch
        self.client = boto3.client("s3", region_name="us-east-2")
        self.logs = logging.getLogger(__name__)
        self.bucket = bucket

    def upload(self, photos=None):
        if photos is None:
            photos = self.batch.get_pending_photos()
        photos = list(photos)
        self.logs.info("Upload batch started: %s pending photos", len(photos))

        for photo in photos:
            started = time.monotonic()
            self.logs.info("Uploading %s", photo.name)
            try:
                self.client.upload_file(
                    Filename=str(photo),
                    Bucket=self.bucket,
                    Key=f"images/testing/{photo.name}",
                )
            
            except (S3UploadFailedError, BotoCoreError, ClientError):
                self.logs.exception("UPLOAD FAILED")
                continue
            
            else:
                self.logs.info("Upload confirmed for %s in %.2f seconds", photo.name, time.monotonic() - started)
                try:
                    self.batch.delete_photo(photo)
                except OSError:
                    self.logs.exception("Uploaded %s but could not delete local photo", photo.name)
                else:
                    self.logs.info("Uploaded and deleted local photo %s", photo.name)
        self.logs.info("Upload batch finished")



