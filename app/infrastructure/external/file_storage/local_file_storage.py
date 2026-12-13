import os
import shutil
import tempfile
from pathlib import Path
from typing import BinaryIO, Callable
from uuid import UUID

from fastapi import UploadFile
from starlette.concurrency import run_in_threadpool

from app.application.errors.exceptions import NotFoundError
from app.domain.models.file import File
from app.domain.repositories.uow import IUnitOfWork


class LocalFileStorage:
    """Store private blobs in a dedicated directory; IDs and ownership stay in Postgres."""

    def __init__(self, directory: str, uow_factory: Callable[[], IUnitOfWork]) -> None:
        self._directory = Path(directory)
        self._uow_factory = uow_factory

    def _write(self, path: Path, source: BinaryIO) -> int:
        self._directory.mkdir(parents=True, exist_ok=True, mode=0o750)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(dir=self._directory, delete=False) as temp:
                temp_path = Path(temp.name)
                shutil.copyfileobj(source, temp)
                size = temp.tell()
            os.replace(temp_path, path)
            return size
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    async def upload_file(self, upload_file: UploadFile) -> File:
        filename = Path((upload_file.filename or "").replace("\\", "/")).name
        if not filename or filename in {".", ".."}:
            filename = "download"
        file = File(
            filename=filename,
            extension=Path(filename).suffix,
            mime_type=upload_file.content_type or "application/octet-stream",
        )
        file.key = file.id
        path = self._directory / file.key
        await upload_file.seek(0)
        file.size = await run_in_threadpool(self._write, path, upload_file.file)
        try:
            async with self._uow_factory() as uow:
                await uow.file.save(file)
        except Exception:
            await run_in_threadpool(path.unlink, missing_ok=True)
            raise
        return file

    async def download_file(self, file_id: str) -> tuple[BinaryIO, File]:
        async with self._uow_factory() as uow:
            file = await uow.file.get_by_id(file_id)
        if not file or not self._is_local_key(file):
            raise NotFoundError("本地存储中找不到该文件")
        try:
            source = await run_in_threadpool((self._directory / file.key).open, "rb")
        except FileNotFoundError as exc:
            raise NotFoundError("本地存储中找不到该文件") from exc
        return source, file

    @staticmethod
    def _is_local_key(file: File) -> bool:
        try:
            return str(UUID(file.id)) == file.id == file.key
        except ValueError:
            return False
