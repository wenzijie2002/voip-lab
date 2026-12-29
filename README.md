# PJSIP VoIP 联调项目

Windows x64 SIP 客户端，包含语音版、H.264 视频版和供实验使用的 Python SIP 注册代理。PJSIP 版本为 2.18。

## 统一客户端

**直接运行**　从 [v0.3.0](https://github.com/wenzijie2002/voip-lab/releases/tag/v0.3.0) 下载 VoIP-unified-win64.zip，完整解压后运行 VoIP.exe。

**源码构建**　双击根目录 build-voip.cmd，或执行 `.\build-voip.cmd Both` 同时准备 Debug 和 Release。见[环境与离线构建说明](deliverables/unified/README.md)。

本分支构建的统一版默认勾选“自动启动 SIP 服务器”。一人点“使用本机地址”并注册，另一人填入相同的服务器地址和端口，使用不同的用户名注册。双方直接拨对方用户名即可。运行包已带代理运行环境，无需另装 Python 或手动启动代理。提供服务的客户端需保持运行。统一版与经典版均默认开启视频，通话前可切换成纯语音。见 [统一版构建与启动](deliverables/unified/README.md)。

## 用已发布的 v0.2.0 运行包联调

v0.2.0 默认手动挂断。旧版 v0.1.0 两端务必加 `--talk-ms 0`。两人使用同一版本，在可信局域网内操作，代理不做鉴权。选择 Wi-Fi 或以太网 IPv4，避开回环和 VPN 虚拟网卡。先接好耳机与摄像头。视频模式在拨号或接听前选择，通话中锁定，需要切换请挂断重拨。仅语音时优先使用 guiua.exe。


从本仓库的 Releases 下载 `voip-win64.zip`，在两台 Windows x64 电脑分别解压。保持 DLL 和 exe 在同一目录。代理跑在 A 电脑，需要 Python 3，B 电脑只需运行客户端。

让两台电脑的局域网地址互相可达。在 A 的 PowerShell 中启动代理。把下面的示例 IP 换成两台电脑的实际地址。

```powershell
$proxyIp = '192.168.1.10'
python .\sipproxy.py --ip $proxyIp --port 15060 --domain example.com --log proxy.jsonl
```

在 A 的另一处终端启动主叫。

```powershell
$proxyIp = '192.168.1.10'
.\guiua.exe --talk-ms 0 --ip $proxyIp --user a --domain example.com --local-port 15070 --rtp-port 14000 --registrar "sip:${proxyIp}:15060" --proxy "sip:${proxyIp}:15060" --uri 'sip:b@example.com'
```

在 B 启动被叫。

```powershell
$proxyIp = '192.168.1.10'
$calleeIp = '192.168.1.11'
.\guiua.exe --talk-ms 0 --ip $calleeIp --user b --domain example.com --local-port 15071 --rtp-port 14010 --registrar "sip:${proxyIp}:15060" --proxy "sip:${proxyIp}:15060"
```

两端注册后，由 A 拨号、B 接听。确认能互相听见再挂断。测视频时，两端换成 `guiua-video.exe` 并加 `--video`。代理的 SIP 端口是 UDP 15060，客户端信令使用 UDP 15070 和 15071。媒体直接在客户端之间传输，媒体地址和端口以协商出的 SDP 为准。

注册前在 B 的实际网卡开始抓包，A 如需记录本机到代理的流量还要同时抓回环。看到两端注册成功再拨号，分别确认双向语音、视频、挂断并反向呼叫（B 的目标改为 sip:a@example.com）。退出后保存抓包与日志。客户端加 --log A-audio.log 等参数区分每轮，默认日志会覆盖。

## 经典版手动构建

需要 VS2022 的 C++ 桌面开发工作负载、Windows SDK 和 Python 3。从仓库根目录在 PowerShell 解包和构建语音版。把 MSBuild 路径中的 `Community` 换成实际安装版本。

```powershell
tar.exe -xzf voip-baseline/pjproject-2.18.tar.gz -C voip-baseline
Copy-Item deliverables/video/audio-config-site.h voip-baseline/pjproject-2.18/pjlib/include/pj/config_site.h
$msbuild = 'C:\Program Files\Microsoft Visual Studio\2022\Community\MSBuild\Current\Bin\MSBuild.exe'
& $msbuild voip-baseline/pjproject-2.18/pjproject-vs14.sln /t:pjsua /p:Configuration=Release /p:Platform=x64 /p:PlatformToolset=v143
python deliverables/gui/build.py --audio
```

视频版使用独立的 PJSIP 源码树。将同一个源码包另行解压至 `deliverables/video/pjproject-video/`，复制 `deliverables/video/video-config-site.h` 到该树的 `pjlib/include/pj/config_site.h`。将 SDL2 2.24.2 VC 开发包解压到 `deliverables/video/third_party/SDL2/`，将 FFmpeg 6.1.3 Windows x64 GPL shared 开发包解压到 `deliverables/video/third_party/ffmpeg6/`。两个包都需要对应的头文件、导入库和运行 DLL。

```powershell
python deliverables/video/patch_projects.py
python deliverables/video/build_video.py
python deliverables/gui/build.py --video
```

GUI 产物在 `deliverables/gui/`。GUI 的 VS 工程在 `deliverables/gui/vs2022/`。回环脚本和各组件的测试代码随源码提供。

视频源码目录下应直接看到 pjproject-vs14.sln，可在新建空目录解包时使用 tar.exe 的 --strip-components=1。若 MSBuild 并行节点等待，追加 /m:1 /nr:false 。Python 使用 Windows 版 CPython。测试需另备 Wireshark、Npcap 和 Pillow。代理与 GUI 自动测试优先使用 PJSUA_EXE 环境变量指定的绝对路径，也会查找 baseline-kit 或从源码构建出的基线。视频测试先将 VIDEO_DEV_A、VIDEO_DEV_B 设为本机两种彩条源的编号。界面和抓包测试会启动客户端，需在允许显示窗口时进行。
