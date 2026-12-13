import logging
import urllib.parse
from typing import BinaryIO, Iterator, Optional

from fastapi import APIRouter, UploadFile, File, Depends, Form
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from app.application.services.file_service import FileService
from app.domain.models.file import File as FileInfo
from app.domain.models.user import User
from app.interfaces.auth import get_current_user
from app.interfaces.schemas import Response
from app.interfaces.service_dependencies import get_file_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/files", tags=["文件模块"])


def _read_chunks(source: BinaryIO) -> Iterator[bytes]:
    while chunk := source.read(64 * 1024):
        yield chunk


@router.post(
    path="",
    response_model=Response[FileInfo],
    summary="对话文件上传接口",
    description="在对话接口中，将文件上传到当前配置的文件存储中"
)
async def upload_file(
        file: UploadFile = File(...),
        session_id: Optional[str] = Form(default=None),
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
) -> Response[FileInfo]:
    """文件上传接口，传递文件返回文件的File信息"""
    fileinfo = await file_service.upload_file(upload_file=file, user_id=current_user.id, session_id=session_id)
    return Response.success(
        msg="上传文件成功",
        data=fileinfo,
    )


@router.get(
    path="/{file_id}",
    response_model=Response[FileInfo],
    summary="获取文件信息接口",
    description="获取指定会话中对应文件的基础信息",
)
async def get_file_info(
        file_id: str,
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
) -> Response[FileInfo]:
    """获取指定会话中对应文件的基础信息"""
    fileinfo = await file_service.get_file_info(file_id, current_user.id)
    return Response.success(
        msg="获取文件信息成功",
        data=fileinfo,
    )


@router.get(
    path="/{file_id}/download",
    summary="文件下载接口",
    description="从沙箱or对象存储中下载指定的文件到本地",
)
async def download_file(
        file_id: str,
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
) -> StreamingResponse:
    """下载指定会话中的指定文件"""
    # 1.调用服务获取文件源数据
    file_data, fileinfo = await file_service.download_file(file_id, current_user.id)

    # 2.对文件中的中文名字进行url编码
    encoded_filename = urllib.parse.quote(fileinfo.filename, safe="")

    # 3.返回文件流数据
    return StreamingResponse(
        content=_read_chunks(file_data),
        media_type=fileinfo.mime_type,
        background=BackgroundTask(file_data.close) if hasattr(file_data, "close") else None,
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{encoded_filename}",
            "Content-Length": str(fileinfo.size)
        }
    )
