import datetime
import os
import shutil
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from config import (
    cn_dub_mod, hook_path_enhanced, hook_path_legacy, mod_dir_to_module,
    modloader_path_enhanced, modloader_path_legacy, modules, rpfs_to_install_static,
    sign_filename, subtitle_mod_dir,
)

PACKAGE_DIR = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
LOG_PATH = PACKAGE_DIR / 'installer.log'

_state_lock = threading.RLock()
_state = {'status': 'idle', 'progress': 0, 'message': ''}
_shutdown_requested = threading.Event()
_operation_thread = None
_log_error = ''


class _OperationCancelled(Exception):
    pass


def request_shutdown():
    with _state_lock:
        _shutdown_requested.set()
        return _operation_thread


def _check_cancelled():
    if _shutdown_requested.is_set():
        raise _OperationCancelled()


def get_operation_status():
    with _state_lock:
        result = _state.copy()
        if _shutdown_requested.is_set() and result['status'] == 'running':
            result['message'] = '正在取消操作，等待当前归档安全停止…'
        if _log_error:
            result['message'] += f'\n日志文件写入失败：{_log_error}'
        return result


def append_output(message, *, detail=None):
    global _log_error
    with _state_lock:
        _state['message'] = message
        try:
            with LOG_PATH.open('a', encoding='utf-8') as log_file:
                timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                log_file.write(f'[{timestamp}] {message}\n')
                if detail:
                    log_file.write(detail + '\n')
        except OSError as exc:
            _log_error = str(exc)


def _set_progress(completed, total):
    with _state_lock:
        _state['progress'] = int(completed * 100 / total)


def _check_game_version(game_dir):
    enhanced = (game_dir / 'GTA5_Enhanced.exe').is_file()
    if not ((enhanced or (game_dir / 'GTA5.exe').is_file()) and
            (game_dir / 'x64').is_dir() and (game_dir / 'update').is_dir()):
        raise ValueError('游戏目录无效，请选择 GTA5.exe 或 GTA5_Enhanced.exe 所在的文件夹')
    append_output(f'游戏目录已识别为{"增强版" if enhanced else "传承版"}')
    return enhanced


def _mod_archive(game_dir, relative_path):
    mods_dir = (game_dir / 'mods').resolve()
    target = mods_dir / relative_path
    resolved = target.resolve()
    if mods_dir not in resolved.parents or resolved == (game_dir / relative_path).resolve():
        raise ValueError(f'Mods 归档路径指向异常位置：{target}')
    if target.is_symlink():
        raise ValueError(f'Mods 归档是符号链接：{target}')
    return target


@contextmanager
def _staging_directory(parent):
    # TemporaryDirectory uses mode 0o700, which can create a private Windows
    # ACL. Files moved out of that directory on the same volume keep that ACL.
    directory = parent / f'.cndub-{uuid4().hex}'
    directory.mkdir()
    try:
        yield directory
    finally:
        shutil.rmtree(directory)


def _install_modloader(game_dir, enhanced):
    paths = (modloader_path_enhanced, hook_path_enhanced) if enhanced else (
        modloader_path_legacy, hook_path_legacy)
    for relative_path in paths:
        _check_cancelled()
        source = PACKAGE_DIR / relative_path
        target = game_dir / source.name
        if target.is_symlink():
            append_output(f'保留已有加载器链接 {target.name}')
            continue
        existing = target.is_file()
        if existing and (not source.is_file() or
                         target.stat().st_size != source.stat().st_size or
                         target.read_bytes() != source.read_bytes()):
            append_output(f'保留已有加载器 {target.name}')
            continue
        # Republish a bundled loader on reinstall to repair its old ACL.
        with _staging_directory(game_dir) as directory:
            staged = directory / source.name
            _copy_file(source, staged)
            _publish_file(staged, target)
        action = '已重新部署' if existing else '已安装'
        append_output(f'{action} {source.name}')


def _archive_inputs(enhanced, selected, directories):
    inputs = []
    for directory in directories:
        _check_cancelled()
        if mod_dir_to_module[directory] not in selected:
            continue
        source = PACKAGE_DIR / cn_dub_mod / directory
        if enhanced and (source / 'enhanced').is_dir():
            source /= 'enhanced'
        if source.is_dir() and any(
                file.is_file() and file.name != sign_filename for file in source.iterdir()):
            inputs.append(source)
        else:
            append_output(f'跳过 {directory}：模组文件缺失或为空')
    return inputs


def _find_subtitle_archive(game_dir):
    from gta_utils import has_rpf_directory

    source = PACKAGE_DIR / cn_dub_mod / subtitle_mod_dir
    for path in ('update/update2.rpf', 'update/update.rpf'):
        _check_cancelled()
        original = game_dir / path
        if not original.is_file():
            continue
        try:
            target = _mod_archive(game_dir, path)
            archive = target if target.exists() else original
            if has_rpf_directory(str(source), str(archive), False, str(game_dir)):
                return path
        except (OSError, RuntimeError, ValueError) as exc:
            append_output(f'无法检查 {path} 的字幕目录：{exc}')
    return None


def _copy_file(source, staged):
    _check_cancelled()
    with source.open('rb') as original, staged.open('xb') as temporary:
        while True:
            _check_cancelled()
            data = original.read(4 * 1024 * 1024)
            if not data:
                return
            temporary.write(data)


def _publish_file(staged, target):
    with _state_lock:
        _check_cancelled()
        os.replace(staged, target)


def _install_archive(game_dir, enhanced, relative_path, inputs):
    _check_cancelled()
    from gta_utils import import2rpf

    original = game_dir / relative_path
    target = _mod_archive(game_dir, relative_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # NG archive keys depend on the basename. Stage in the same volume under that name.
    with _staging_directory(target.parent) as directory:
        staged = directory / target.name
        _copy_file(target if target.exists() else original, staged)
        for source in inputs:
            _check_cancelled()
            detail = import2rpf(str(source), str(staged), enhanced, str(game_dir),
                                check_cancelled=_check_cancelled)
            _check_cancelled()
            append_output(f'已导入 {source.name} 到 {relative_path}', detail=detail)
        _publish_file(staged, target)


def _install(game_dir, enhanced, selected):
    if not selected:
        raise ValueError('请至少选择一个要安装的模块')
    if not (PACKAGE_DIR / cn_dub_mod).is_dir():
        raise FileNotFoundError(f'未找到模组文件夹：{PACKAGE_DIR / cn_dub_mod}')
    subtitle_archive = None
    subtitle_notice = ''
    if mod_dir_to_module[subtitle_mod_dir] in selected:
        if enhanced:
            subtitle_notice = '增强版不支持配套字幕'
        else:
            subtitle_archive = _find_subtitle_archive(game_dir)
            if subtitle_archive is None:
                subtitle_notice = '未在 update2.rpf 或 update.rpf 中找到可用的配套字幕目录'
            else:
                append_output(f'配套字幕将导入 {subtitle_archive}')
        if subtitle_notice:
            append_output(f'跳过配套字幕：{subtitle_notice}')

    archives = []
    for path, directories in rpfs_to_install_static.items():
        if enhanced and path in ('update/update2.rpf', 'x64c.rpf'):
            continue
        inputs = _archive_inputs(enhanced, selected, [
            directory for directory in directories
            if directory != subtitle_mod_dir or path == subtitle_archive
        ])
        if not inputs:
            continue
        if not (game_dir / path).is_file():
            append_output(f'跳过 {path}：游戏原始归档不存在')
            continue
        archives.append((path, inputs))
    if not archives:
        raise RuntimeError(subtitle_notice or '没有可安装的模组归档，请检查已选模块和模组文件')

    _install_modloader(game_dir, enhanced)
    installed = 0
    failures = []
    workers = min(4, len(archives), os.cpu_count() or 1)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(_install_archive, game_dir, enhanced, path, inputs): path
            for path, inputs in archives
        }
        try:
            for completed, future in enumerate(as_completed(futures), 1):
                _check_cancelled()
                path = futures[future]
                try:
                    future.result()
                    installed += 1
                    append_output(f'{path} 安装完成')
                except _OperationCancelled:
                    raise
                except Exception as exc:
                    error = f'{path}：{exc}'
                    failures.append(error)
                    append_output(f'安装失败 {error}', detail=traceback.format_exc())
                _set_progress(completed, len(futures))
        finally:
            if _shutdown_requested.is_set():
                for future in futures:
                    future.cancel()

    _check_cancelled()
    if failures:
        raise RuntimeError(f'已安装 {installed} 个归档，失败 {len(failures)} 个\n' + '\n'.join(failures))
    message = f'安装完成！已更新 {installed} 个 RPF 归档'
    if subtitle_notice:
        message += f'\n跳过配套字幕：{subtitle_notice}'
    return message


def _uninstall(game_dir):
    failures = []
    removed = 0
    for completed, path in enumerate(rpfs_to_install_static, 1):
        _check_cancelled()
        try:
            target = _mod_archive(game_dir, path)
            with _state_lock:
                _check_cancelled()
                exists = target.exists()
                if exists:
                    target.unlink()
            if exists:
                removed += 1
                append_output(f'已删除 {path}')
        except (OSError, ValueError) as exc:
            failures.append(f'{path}：{exc}')
        _set_progress(completed, len(rpfs_to_install_static))
    if failures:
        raise RuntimeError(f'已卸载 {removed} 个归档，失败 {len(failures)} 个\n' + '\n'.join(failures))
    return f'卸载完成！已删除 {removed} 个 RPF 归档'


def _run_operation(action, game_directory, selected):
    status = 'failed'
    try:
        _check_cancelled()
        append_output(f'开始{action}，完成前请勿关闭安装器')
        if not game_directory or not game_directory.strip():
            raise ValueError('请先选择游戏目录')
        game_dir = Path(game_directory).resolve()
        enhanced = _check_game_version(game_dir)
        message = _install(game_dir, enhanced, selected) if action == '安装' else _uninstall(game_dir)
        _check_cancelled()
        append_output(message)
        status = 'succeeded'
    except _OperationCancelled:
        status = 'cancelled'
        append_output(f'已取消{action}，已完成的归档操作保留')
    except Exception as exc:
        append_output(f'{action}失败：{exc}', detail=traceback.format_exc())
    finally:
        with _state_lock:
            _state['status'] = status


def _start_operation(action, game_directory, selected=()):
    global _log_error, _operation_thread
    with _state_lock:
        if _shutdown_requested.is_set() or _state['status'] == 'running':
            return False
        _log_error = ''
        _state.update(status='running', progress=0, message=f'正在启动{action}…')
        try:
            _operation_thread = threading.Thread(
                target=_run_operation, args=(action, game_directory, selected), daemon=False
            )
            _operation_thread.start()
        except Exception as exc:
            _operation_thread = None
            append_output(f'{action}启动失败：{exc}')
            _state['status'] = 'failed'
    return True


def install_main(game_directory, selected_modules=None):
    selected = frozenset(modules if selected_modules is None else (
        name for name in modules if name in selected_modules
    ))
    return _start_operation('安装', game_directory, selected)


def uninstall_main(game_directory):
    return _start_operation('卸载', game_directory)
