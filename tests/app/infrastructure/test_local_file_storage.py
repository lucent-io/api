import io
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import UploadFile

from app.application.errors.exceptions import NotFoundError
from app.application.services.file_service import FileService
from app.infrastructure.external.file_storage.local_file_storage import LocalFileStorage


@pytest.mark.asyncio
async def test_local_storage_round_trips_binary_and_rejects_invalid_key(tmp_path):
    repository = SimpleNamespace(save=AsyncMock(), get_by_id=AsyncMock())

    @asynccontextmanager
    async def uow():
        yield SimpleNamespace(file=repository)

    storage = LocalFileStorage(str(tmp_path), uow)
    data = b"a\x00b\xffc"
    file = await storage.upload_file(UploadFile(file=io.BytesIO(data), filename="document.bin"))
    repository.save.assert_awaited_once_with(file)
    repository.get_by_id.return_value = file

    assert file.filename == "document.bin"
    assert file.size == len(data)
    stream, stored = await storage.download_file(file.id)
    with stream:
        assert stream.read() == data
    assert stored.id == file.id

    repository.get_by_id.return_value = file.model_copy(update={"key": "../not-a-blob"})
    with pytest.raises(NotFoundError):
        await storage.download_file(file.id)


@pytest.mark.asyncio
async def test_file_service_checks_session_before_uploading():
    session = SimpleNamespace(get_by_id=AsyncMock(return_value=SimpleNamespace(user_id="other")))
    storage = SimpleNamespace(upload_file=AsyncMock())

    class Uow:
        async def __aenter__(self):
            self.session = session
            return self

        async def __aexit__(self, *_):
            pass

    with pytest.raises(NotFoundError):
        await FileService(Uow, storage).upload_file(
            UploadFile(file=io.BytesIO(b"test"), filename="test.txt"), "owner", "session"
        )
    storage.upload_file.assert_not_awaited()
