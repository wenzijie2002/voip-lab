# PJSIP VoIP 联调项目

Windows x64 SIP 客户端，包含语音版、H.264 视频版和供实验使用的 Python SIP 注册代理。PJSIP 版本为 2.18。

## 用运行包联调

从本仓库的 Releases 下载 `voip-win64.zip`，在两台 Windows x64 电脑分别解压。保持 DLL 和 exe 在同一目录。代理跑在 A 电脑，需要 Python 3，B 电脑只需运行客户端。

让两台电脑的局域网地址互相可达。在 A 的 PowerShell 中启动代理。把下面的示例 IP 换成两台电脑的实际地址。

```powershell
$proxyIp = '192.168.1.10'
python .\sipproxy.py --ip $proxyIp --port 15060 --domain example.com --log proxy.jsonl
```

在 A 的另一处终端启动主叫。

```powershell
$proxyIp = '192.168.1.10'
.\guiua.exe --ip $proxyIp --user a --domain example.com --local-port 15070 --rtp-port 14000 --registrar "sip:${proxyIp}:15060" --proxy "sip:${proxyIp}:15060" --uri 'sip:b@example.com'
```

在 B 启动被叫。

```powershell
$proxyIp = '192.168.1.10'
$calleeIp = '192.168.1.11'
.\guiua.exe --ip $calleeIp --user b --domain example.com --local-port 15071 --rtp-port 14010 --registrar "sip:${proxyIp}:15060" --proxy "sip:${proxyIp}:15060"
```

两端注册后，由 A 拨号、B 接听。确认能互相听见再挂断。测视频时，两端换成 `guiua-video.exe` 并加 `--video`。代理的 SIP 端口是 UDP 15060，客户端信令使用 UDP 15070 和 15071。媒体直接在客户端之间传输，媒体地址和端口以协商出的 SDP 为准。

## 从源码构建

需要 VS2022 的 C++ 桌面开发工作负载、Windows SDK 和 Python 3。从仓库根目录在 PowerShell 解包和构建语音版。把 MSBuild 路径中的 `Community` 换成实际安装版本。

```powershell
tar.exe -xzf voip-baseline/pjproject-2.18.tar.gz -C voip-baseline
Copy-Item deliverables/video/audio-config-site.h voip-baseline/pjproject-2.18/pjlib/include/pj/config_site.h
$msbuild = 'C:\Program Files\Microsoft Visual Studio\2022\Community\MSBuild\Current\Bin\MSBuild.exe'
& $msbuild voip-baseline/pjproject-2.18/pjproject-vs14.sln /t:pjsua /p:Configuration=Release /p:Platform=x64 /p:PlatformToolset=v143
python deliverables/gui/build.py
```

视频版使用独立的 PJSIP 源码树。将同一个源码包另行解压至 `deliverables/video/pjproject-video/`，复制 `deliverables/video/video-config-site.h` 到该树的 `pjlib/include/pj/config_site.h`。将 SDL2 2.24.2 VC 开发包解压到 `deliverables/video/third_party/SDL2/`，将 FFmpeg 6.1.3 Windows x64 GPL shared 开发包解压到 `deliverables/video/third_party/ffmpeg6/`。两个包都需要对应的头文件、导入库和运行 DLL。

```powershell
python deliverables/video/patch_projects.py
python deliverables/video/build_video.py
python deliverables/gui/build.py --video
```

GUI 产物在 `deliverables/gui/`。GUI 的 VS 工程在 `deliverables/gui/vs2022/`。回环脚本和各组件的测试代码随源码提供。
