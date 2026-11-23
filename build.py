import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from config import cn_dub_mod, sign_file, sign_filename

ROOT = Path(__file__).resolve().parent
INSTALLER_NAME = 'GTAV中配MOD安装器.exe'


def package_exe(dist_path):
    subprocess.run(
        [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--distpath', str(dist_path), 'build.spec'],
        cwd=ROOT, check=True,
    )
    executable = dist_path / INSTALLER_NAME
    if not executable.is_file():
        raise FileNotFoundError(executable)
    return executable


def build_frontend():
    subprocess.run(['npm.cmd', 'run', 'build'], cwd=ROOT / 'Frontend', check=True)


def copy_sign_to_rpf_dirs():
    source = ROOT / sign_file
    if not source.is_file():
        raise FileNotFoundError(source)
    for directory in (ROOT / cn_dub_mod).rglob('*'):
        if directory.is_dir():
            shutil.copy2(source, directory / sign_filename)


def sign_exe(executable, thumbprint, timestamp_server):
    script = r"""
$ErrorActionPreference = 'Stop'
$certificate = Get-Item -LiteralPath ("Cert:\CurrentUser\My\" + $env:CNDUB_CERT_THUMBPRINT)
if (-not $certificate.HasPrivateKey -or $certificate.NotBefore -gt (Get-Date) -or $certificate.NotAfter -lt (Get-Date)) {
    throw 'Code signing certificate has no private key or is outside its validity period.'
}
$signing = @{
    LiteralPath = $env:CNDUB_SIGNING_TARGET
    Certificate = $certificate
    HashAlgorithm = 'SHA256'
}
if ($env:CNDUB_TIMESTAMP_SERVER) { $signing.TimestampServer = $env:CNDUB_TIMESTAMP_SERVER }
Set-AuthenticodeSignature @signing | Out-Null
$signature = Get-AuthenticodeSignature -LiteralPath $env:CNDUB_SIGNING_TARGET
if ($signature.SignerCertificate.Thumbprint -ne $certificate.Thumbprint) {
    throw 'Embedded signer does not match the requested certificate.'
}
if ($env:CNDUB_TIMESTAMP_SERVER -and -not $signature.TimeStamperCertificate) {
    throw 'Requested Authenticode timestamp is missing.'
}
if ($signature.Status -ne 'Valid') {
    if ($certificate.Subject -ne $certificate.Issuer -or $signature.Status -notin @('UnknownError', 'NotTrusted')) {
        throw $signature.StatusMessage
    }
    Write-Warning $signature.StatusMessage
}
'Authenticode signer: ' + $signature.SignerCertificate.Thumbprint
if ($signature.TimeStamperCertificate) { 'Timestamp certificate: ' + $signature.TimeStamperCertificate.Subject }
"""
    env = dict(
        os.environ,
        CNDUB_CERT_THUMBPRINT=thumbprint,
        CNDUB_SIGNING_TARGET=str(executable),
        CNDUB_TIMESTAMP_SERVER=timestamp_server or '',
    )
    powershell = shutil.which('pwsh.exe') or 'powershell.exe'
    subprocess.run(
        [powershell, '-NoProfile', '-NonInteractive', '-Command', script],
        env=env, cwd=ROOT, check=True, timeout=120,
    )


def build_main(args):
    dist_path = Path(args.dist_path).resolve()
    if args.build_frontend:
        build_frontend()
        print('Frontend built.', flush=True)

    if args.copy_sign_file:
        copy_sign_to_rpf_dirs()
        print('Copied mod documentation to RPF directories.', flush=True)

    if args.pack_exe:
        executable = package_exe(dist_path)
        if args.sign_thumbprint:
            sign_exe(executable, args.sign_thumbprint, args.timestamp_server)
        print(f'Executable built: {executable}', flush=True)

    if args.copy_utils:
        shutil.copytree(ROOT / 'pre_install', dist_path / 'pre_install', dirs_exist_ok=True)
        print('Prerequisites copied.', flush=True)

    if args.copy_mod_dir:
        shutil.copytree(ROOT / cn_dub_mod, dist_path / cn_dub_mod, dirs_exist_ok=True)
        print('Mod files copied.', flush=True)

    print('Build finished.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--build_frontend', action='store_true', default=True, help='编译前端页面')
    parser.add_argument('--copy-sign-file', action='store_true', default=True, help='拷贝模组说明到每个 RPF 文件夹')
    parser.add_argument('--pack-exe', action='store_true', default=True, help='打包 EXE')
    parser.add_argument('--copy-utils', action='store_true', default=True, help='拷贝前置工具')
    parser.add_argument('--copy-mod-dir', action='store_true', default=True, help='拷贝模组文件')
    parser.add_argument('--dist_path', default=r'E:\GTA5_Chinese\gta5_chinese_dubbed', help='构建输出路径')
    parser.add_argument('--sign-thumbprint', help='当前用户个人证书存储里的代码签名证书指纹')
    parser.add_argument('--timestamp-server', help='Authenticode 时间戳服务地址')
    args = parser.parse_args()
    if args.sign_thumbprint and not re.fullmatch(r'[0-9A-Fa-f]{40}', args.sign_thumbprint):
        parser.error('--sign-thumbprint 必须是 40 位十六进制指纹')
    if args.timestamp_server and not args.sign_thumbprint:
        parser.error('--timestamp-server 需要搭配 --sign-thumbprint')
    build_main(args)
