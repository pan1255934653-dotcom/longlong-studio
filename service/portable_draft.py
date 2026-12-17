"""Import an exported Longlong draft on the editor's computer; stdlib only.

This module is copied into downloaded drafts as import_jianying.py. It neither
contacts the server nor starts Jianying, and does not need server dependencies.
"""
import argparse
from contextlib import contextmanager
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import shutil
import subprocess
import stat
import sys
import tempfile
import time
from uuid import uuid4


MANIFEST='longlong-portable.json'


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def match_media_access(source, target, output, info):
    # Preserve who can read a handoff file without copying immutable/Finder flags.
    if os.name == 'posix' and not sys.platform.startswith('linux'):
        created = os.fstat(output.fileno())
        if created.st_gid != info.st_gid:
            os.fchown(output.fileno(), -1, info.st_gid)
        os.fchmod(output.fileno(), info.st_mode & 0o666)
    copy_file_acl(source, target, output, info, preserve_owner=False)
    latest=source.stat()
    if not os.path.samestat(info,latest) or info.st_ctime_ns!=latest.st_ctime_ns:
        raise ValueError('源素材在复制权限时发生变化，请重新导出。')


def create_private_draft_file(target):
    # Encoders reopen the output by path. Do not expose partially encoded frames
    # through permissions inherited from a shared draft library.
    with os.fdopen(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'wb') as output:
        if sys.platform == 'darwin':
            replace_macos_acl(None, output.fileno())
        elif sys.platform.startswith('linux'):
            created = os.fstat(output.fileno())
            try:
                with linux_access_errors():
                    private_linux_file(output.fileno(), 0o600, linux_file_acl(output.fileno()))
            except OSError:
                try:
                    if os.path.samestat(created, target.lstat()):
                        target.unlink()
                except FileNotFoundError:
                    pass
                raise
        elif os.name == 'nt':
            set_windows_owner_only_dacl(target)


def finish_playback_file(source, target):
    with source.open('rb') as original, target.open('rb') as output:
        match_media_access(source, target, output, os.fstat(original.fileno()))


def copy_draft_file(source, target):
    """Copy handoff bytes without inheriting source flags that prevent cleanup."""
    hashed = hashlib.sha256()
    create_private_draft_file(target)
    with source.open('rb') as original, target.open('wb') as output:
        info = os.fstat(original.fileno())
        while block := original.read(1024*1024):
            output.write(block)
            hashed.update(block)
        output.flush()
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
        # Source ACLs can legitimately forbid changes to timestamps or contents.
        # Give the finished copy that policy only after the last such write.
        match_media_access(source, target, output, info)
    return hashed.hexdigest()


def remove_staging_tree(folder):
    """Discard only the caller's unpublished draft, including protected local copies."""
    try:
        shutil.rmtree(folder)
        return
    except PermissionError:
        pass
    # Media ACLs can deny deletion. Repair only our private staging copy, never
    # the source, a published project or the target of a symbolic link.
    for directory, subdirs, files in os.walk(folder, topdown=True, followlinks=False):
        for path in [Path(directory), *(Path(directory)/n for n in subdirs+files)]:
            if path.is_symlink() or not path.exists():
                continue
            if path.is_file() and path.stat().st_nlink > 1:
                continue  # Permission repairs must not change another link outside staging.
            if sys.platform == 'darwin':
                flags = path.stat().st_flags
                if flags & (stat.UF_IMMUTABLE | stat.UF_APPEND):
                    os.chflags(path,flags & ~(stat.UF_IMMUTABLE | stat.UF_APPEND))
            path.chmod(0o700 if path.is_dir() else 0o600)
            if sys.platform == 'darwin':
                subprocess.run(['/bin/chmod','-N',str(path)], check=True, capture_output=True)
            elif os.name == 'nt':
                set_windows_owner_only_dacl(path)
    shutil.rmtree(folder)


def set_windows_owner_only_dacl(path):
    # The owner of our temporary file gets the ability to remove it, with no
    # newly granted read access for other users of a shared library.
    api = ctypes.WinDLL('advapi32', use_last_error=True)
    descriptor = ctypes.c_void_p()
    if not api.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            ctypes.c_wchar_p('D:P(A;;FA;;;OW)'), 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not api.SetFileSecurityW(ctypes.c_wchar_p(str(path)), ctypes.c_uint32(0x80000004), descriptor):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        ctypes.WinDLL('kernel32').LocalFree(descriptor)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write_json(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def default_roots():
    home=Path.home()
    candidates=[home/'Movies/JianyingPro/User Data/Projects/com.lveditor.draft',
                home/'Documents/JianyingPro/User Data/Projects/com.lveditor.draft',
                home/'AppData/Local/JianyingPro/User Data/Projects/com.lveditor.draft']
    return [p for p in candidates if (p/'root_meta_info.json').is_file()]


def package_file(source, relative):
    path = source / relative
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(source):
        raise ValueError('交接包文件缺失或指向包外：'+relative)
    return path


def media_file(source,relative):
    if not isinstance(relative,str) or '\\' in relative:
        raise ValueError('素材相对路径格式不正确。')
    parts=PurePosixPath(relative).parts
    if len(parts)!=2 or parts[0]!='media' or parts[1] in ('.','..') or ':' in parts[1]:
        raise ValueError('素材必须位于包内media目录。')
    return package_file(source, relative)


def relocate(value,paths):
    if isinstance(value,list):return [relocate(v,paths) for v in value]
    if not isinstance(value,dict):return value
    result={}
    for key,item in value.items():
        if key in {'path','file_Path'} and isinstance(item,str) and item:
            normalized=item.replace('\\','/')
            result[key]=paths.get(normalized,item)
        else:result[key]=relocate(item,paths)
    return result


def library_index(root):
    index = root / 'root_meta_info.json'
    if index.is_symlink():
        raise ValueError('剪映草稿索引是链接，请选择包含原索引文件的草稿目录。')
    if not index.is_file():
        raise ValueError('请选择剪映设置中的草稿目录（含 root_meta_info.json）。首次使用请先在剪映创建一个空草稿；远程工作台可下载剪映草稿 ZIP 在剪辑电脑导入。')
    return index


def read_catalog(root):
    index = library_index(root)
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
    with os.fdopen(os.open(index, flags), 'rb') as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or not os.path.samestat(info, index.lstat()):
            raise ValueError('剪映索引在导入期间发生变化，请先退出剪映再重试。')
        return source.read(), info


def windows_catalog_security(path, fields):
    """Read the requested parts of a self-relative Windows security descriptor."""
    api = ctypes.WinDLL('advapi32', use_last_error=True)
    size = ctypes.c_uint32()
    get = api.GetFileSecurityW
    get.argtypes = (ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                    ctypes.POINTER(ctypes.c_uint32))
    get(str(path), fields, None, 0, ctypes.byref(size))
    if not size.value:
        raise ctypes.WinError(ctypes.get_last_error())
    descriptor = ctypes.create_string_buffer(size.value)
    if not get(str(path), fields, descriptor, size.value, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    return descriptor


def read_macos_acl(libc, fd):
    libc.acl_get_fd_np.restype = ctypes.c_void_p
    acl = libc.acl_get_fd_np(fd, 0x100)  # Darwin ACL_TYPE_EXTENDED
    if not acl and ctypes.get_errno() != errno.ENOENT:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return acl


def replace_macos_acl(source_fd, target_fd):
    # Assign the complete ACL. Merging it would retain permissions inherited from the library.
    libc = ctypes.CDLL(None, use_errno=True)
    libc.acl_init.restype = ctypes.c_void_p
    acl = read_macos_acl(libc, source_fd) if source_fd is not None else None
    if not acl:
        acl = libc.acl_init(0)
    if not acl:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    try:
        if libc.acl_set_fd_np(target_fd, ctypes.c_void_p(acl), 0x100) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
    finally:
        libc.acl_free(ctypes.c_void_p(acl))


LINUX_ACL = 'system.posix_acl_access'
_ACL_UNAVAILABLE = object()
TARGET_ACCESS_HINT = '目标目录无法核验文件权限。导出时请使用支持 Linux 文件权限的本地工作卷。已下载 ZIP 的剪辑人员可在本地磁盘选择草稿库，再运行导入器。'


class DraftAccessError(OSError):
    """An actionable file-access error that can also be shown in a download receipt."""
    def __str__(self):
        return self.strerror


@contextmanager
def linux_access_errors():
    try:
        yield
    except DraftAccessError:
        raise
    except PermissionError as error:
        raise DraftAccessError(error.errno, '系统拒绝读取或设置文件权限。请核对当前账号对原文件及目标目录的权限后重试。') from error
    except OSError as error:
        if error.errno != errno.ENOTSUP:
            raise
        raise DraftAccessError(error.errno, '当前挂载无法完整复制文件权限。请改用支持 Linux 文件权限的本地工作卷或本地草稿库。') from error


def linux_file_acl(fd):
    try:
        names = os.listxattr(fd)
    except OSError as error:
        if error.errno == errno.ENOTSUP:
            return _ACL_UNAVAILABLE
        raise
    return os.getxattr(fd, LINUX_ACL) if LINUX_ACL in names else None


def archive_media_privately(media):
    """A portable ZIP has mode bits, but cannot transport native per-user access rules."""
    if os.name == 'nt':
        return True  # A Windows DACL cannot be represented by a Unix mode.
    if isinstance(media, Path):
        with media.open('rb') as source:
            return archive_media_privately(source)
    try:
        if sys.platform.startswith('linux'):
            return linux_file_acl(media.fileno()) is not None
        if sys.platform == 'darwin':
            libc = ctypes.CDLL(None, use_errno=True)
            acl = read_macos_acl(libc, media.fileno())
            if not acl:
                return False
            libc.acl_free(ctypes.c_void_p(acl))
    except OSError as error:
        # The bytes are readable, but the ZIP cannot safely retain group access.
        if error.errno not in (errno.ENOTSUP, errno.EPERM, errno.EACCES):
            raise
    return True


def private_linux_file(fd, mode, inherited):
    if inherited is _ACL_UNAVAILABLE:
        raise DraftAccessError(errno.ENOTSUP, TARGET_ACCESS_HINT)
    os.fchmod(fd, mode)
    if inherited is not None:
        os.removexattr(fd, LINUX_ACL)
    actual = os.fstat(fd)
    if (actual.st_uid != os.geteuid() or stat.S_IMODE(actual.st_mode) != mode
            or linux_file_acl(fd) is not None):
        raise DraftAccessError(errno.ENOTSUP, '无法确认素材副本仅创建者可读，请在本地工作卷导出剪映草稿。')


def copy_linux_access(original, output, info, *, catalog):
    src, dst = original.fileno(), output.fileno()
    source_acl = linux_file_acl(src)
    if source_acl is _ACL_UNAVAILABLE and catalog:
        raise DraftAccessError(errno.ENOTSUP, '无法读取剪映索引的访问权限。请在剪辑电脑的本地磁盘选择草稿库，再运行随包导入器。')
    inherited = linux_file_acl(dst)
    if inherited is _ACL_UNAVAILABLE:
        raise DraftAccessError(errno.ENOTSUP, TARGET_ACCESS_HINT)
    created = os.fstat(dst)
    if source_acl is _ACL_UNAVAILABLE:
        # A host bind can hide a named ACL despite exposing a broad Unix mode.
        # Only the process that already read the media may read this new copy.
        private_linux_file(dst, 0o400, inherited)
        return
    if created.st_gid != info.st_gid or (catalog and created.st_uid != info.st_uid):
        os.fchown(dst, info.st_uid if catalog else -1, info.st_gid)
    # Replace inherited grants while the file is still private, before applying its final mode.
    if source_acl is not None:
        os.setxattr(dst, LINUX_ACL, source_acl)
    else:
        if inherited is not None:
            os.removexattr(dst, LINUX_ACL)
        os.fchmod(dst, info.st_mode & (0o777 if catalog else 0o666))


def copy_file_acl(index, path, output, info, *, preserve_owner=True):
    if os.name == 'nt':
        descriptor = windows_catalog_security(index, 7)  # owner, primary group and DACL
        api = ctypes.WinDLL('advapi32', use_last_error=True)
        control, revision = ctypes.c_ushort(), ctypes.c_uint32()
        if not api.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)):
            raise ctypes.WinError(ctypes.get_last_error())
        # Keep the original protection against (or participation in) inherited ACEs.
        flags = 4 | (0x80000000 if control.value & 0x1000 else 0x20000000)
        # Most editors own their catalog. Only request a change of owner/group when needed.
        owner_group = 3
        if preserve_owner and windows_catalog_security(index, owner_group).raw != windows_catalog_security(path, owner_group).raw:
            flags |= owner_group
        set_acl = api.SetFileSecurityW
        set_acl.argtypes = (ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p)
        if not set_acl(str(path), flags, descriptor):
            raise ctypes.WinError(ctypes.get_last_error())
        return
    with index.open('rb') as original:
        if not os.path.samestat(os.fstat(original.fileno()), info):
            raise ValueError('剪映索引在导入期间发生变化，请退出剪映再重试。')
        if sys.platform == 'darwin':
            replace_macos_acl(original.fileno(), output.fileno())
        elif sys.platform.startswith('linux'):
            with linux_access_errors():
                copy_linux_access(original, output, info, catalog=preserve_owner)


def write_catalog_copy(path, raw, source):
    # A shared library may have a broader directory mode than the index itself.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)
    with os.fdopen(os.open(path, flags, 0o600), 'wb') as output:
        if os.name == 'posix' and not sys.platform.startswith('linux'):
            created = os.fstat(output.fileno())
            if (created.st_uid, created.st_gid) != (source.st_uid, source.st_gid):
                os.fchown(output.fileno(), source.st_uid, source.st_gid)
            os.fchmod(output.fileno(), source.st_mode & 0o777)
        copy_file_acl(path.parent/'root_meta_info.json', path, output, source)
        output.write(raw)


def write_staged_draft(stage, destination, content, meta, paths):
    meta = relocate(meta, paths)
    meta.update(draft_fold_path=str(destination), draft_root_path=str(destination.parent),
                draft_json_file=str(destination/'draft_info.json'))
    write_json(stage/'draft_info.json', relocate(content, paths))
    write_json(stage/'draft_meta_info.json', meta)
    return meta


def register_draft(stage, destination, content, meta, paths):
    """Publish a prepared folder and its catalog entry together, across import processes."""
    root = destination.parent
    index = library_index(root)
    meta = write_staged_draft(stage, destination, content, meta, paths)

    # Old downloaded importers also use this filename and exclusive creation.
    lock = root/'.longlong-import.lock'
    deadline = time.monotonic() + 5
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise ValueError('另一次导入尚未结束，请稍后重试。异常中断后确认没有导入进程再移除 .longlong-import.lock。') from None
            time.sleep(.05)
    identifier = uuid4().hex
    temporary_index = root/('.longlong-index-'+identifier+'.tmp')
    backup = root/('root_meta_info.longlong-backup-'+identifier+'.json')
    published = False
    try:
        os.close(fd)
        original, info = read_catalog(root)
        win_security = windows_catalog_security(index, 7).raw if os.name == 'nt' else None
        catalog = json.loads(original.decode('utf-8-sig'))
        if not isinstance(catalog, dict) or not isinstance(catalog.get('all_draft_store'), list):
            raise ValueError('剪映草稿索引格式不正确，已有草稿保留。')
        catalog['all_draft_store'].insert(0, meta)
        updated = (json.dumps(catalog, ensure_ascii=False, indent=2)+'\n').encode('utf-8')
        write_catalog_copy(temporary_index, updated, info)
        write_catalog_copy(backup, original, info)
        if destination.exists():
            raise ValueError('同名草稿已存在，请重试。')
        stage.rename(destination)
        try:
            current, latest = read_catalog(root)
            if (current != original or not os.path.samestat(info, latest) or
                    (win_security is not None and win_security != windows_catalog_security(index, 7).raw) or
                    (info.st_mode, info.st_ctime_ns) != (latest.st_mode, latest.st_ctime_ns)):
                raise ValueError('剪映索引在导入期间发生变化，请先退出剪映再重试。')
            temporary_index.replace(index)
        except (OSError, ValueError):
            remove_staging_tree(destination)
            raise
        published = True
        return dict(path=str(destination), registered=True, indexBackup=str(backup))
    finally:
        temporary_index.unlink(missing_ok=True)
        if not published:
            backup.unlink(missing_ok=True)
        lock.unlink(missing_ok=True)


def import_draft(source,draft_root):
    source=Path(source).expanduser().resolve()
    root=Path(draft_root).expanduser().resolve()
    library_index(root)
    manifest=read_json(package_file(source,MANIFEST))
    if manifest.get('format')!='longlong-portable-draft' or manifest.get('version')!=1:
        raise ValueError('不是受支持的龙龙AI剪映交接包。')
    files=manifest.get('media')
    if not isinstance(files,list) or not files:raise ValueError('交接包没有素材清单。')
    verified=[];originals=set();relatives=set()
    for entry in files:
        path=media_file(source,entry['relativePath'])
        original=entry['originalPath'].replace('\\','/')
        if original in originals or entry['relativePath'] in relatives:
            raise ValueError('素材清单含重复路径。')
        originals.add(original);relatives.add(entry['relativePath'])
        if path.stat().st_size!=entry['size'] or digest(path)!=entry['sha256']:
            raise ValueError('素材校验失败：'+entry['relativePath'])
        verified.append((entry,path,original))
    content=read_json(package_file(source,'draft_info.json'));meta=read_json(package_file(source,'draft_meta_info.json'))
    for kind in ('videos','audios'):
        for material in content.get('materials',{}).get(kind,[]):
            if material.get('path','').replace('\\','/') not in originals:
                raise ValueError('工程引用了清单以外的素材；未导入。')
    for group in meta.get('draft_materials', []):
        for material in group.get('value', []):
            path = material.get('file_Path') if isinstance(material, dict) else None
            if path and path.replace('\\','/') not in originals:
                raise ValueError('草稿素材池引用了清单以外的素材。')
    destination=root/('龙龙AI_'+time.strftime('%Y%m%d_%H%M%S')+'_'+uuid4().hex[:12])
    with tempfile.TemporaryDirectory(prefix='.longlong-import-', dir=root) as temporary:
        stage=Path(temporary)/'draft'
        try:
            (stage/'media').mkdir(parents=True)
            paths={old:str(destination/entry['relativePath']) for entry,_,old in verified}
            for entry,path,_ in verified:
                copied=stage/entry['relativePath']
                if copy_draft_file(path,copied)!=entry['sha256'] or digest(copied)!=entry['sha256']:
                    raise ValueError('复制后素材校验失败。')
            content['id']=str(uuid4()).upper()
            now=time.time_ns()//1000
            meta.update(draft_id=str(uuid4()), tm_draft_create=now, tm_draft_modified=now)
            for name in ('龙龙AI_交接清单.json','龙龙AI_一致性检查.json','交接说明.txt'):
                if (source/name).exists() or (source/name).is_symlink():
                    copy_draft_file(package_file(source,name),stage/name)
            result=register_draft(stage,destination,content,meta,paths)
            return dict(result,mediaCount=len(verified))
        finally:
            if stage.exists():remove_staging_tree(stage)


def entered_draft_root(value):
    value=value.strip()
    if not value or Path(value).is_dir():
        return value
    if os.name=='posix':
        # Finder may paste one shell-escaped path into Terminal. Parse it as text only.
        try:parts=shlex.split(value)
        except ValueError:return value
        if len(parts)==1 and Path(parts[0]).expanduser().is_dir():return parts[0]
    if len(value)>=2 and value[0]==value[-1]=='"':return value[1:-1]
    return value


def main():
    parser=argparse.ArgumentParser(description='将龙龙AI交接包导入本机剪映；请先退出剪映，保留原草稿并创建新副本。')
    parser.add_argument('--source',default=str(Path(__file__).resolve().parent))
    parser.add_argument('--draft-root',help='剪映设置中显示的草稿目录')
    parser.add_argument('--interactive',action='store_true')
    args=parser.parse_args()
    try:
        root=args.draft_root
        if not root:
            roots=default_roots()
            if len(roots)==1:root=str(roots[0])
        if args.interactive:
            print('请保存工作并退出剪映。导入只新增草稿，不覆盖已有工程。')
            root=entered_draft_root(input('草稿目录'+(' ['+root+']' if root else '')+'：')) or root
        if not root:raise ValueError('无法唯一确定草稿目录，请使用--draft-root指定剪映设置中的草稿目录。')
        result=import_draft(args.source,root)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        print('导入完成。现在打开剪映，在草稿列表中核对素材、声音与字幕。')
        return 0
    except (OSError,ValueError,KeyError,TypeError) as error:
        print('导入失败：'+str(error),file=sys.stderr)
        return 1


if __name__=='__main__':raise SystemExit(main())
