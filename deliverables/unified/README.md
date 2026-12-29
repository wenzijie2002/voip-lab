# VoIP 统一客户端

## 一键构建

只想通话时，在 [v0.3.0](https://github.com/wenzijie2002/voip-lab/releases/tag/v0.3.0) 下载 `VoIP-unified-win64.zip`，解压运行 VoIP.exe。Source code 和 voip-sdk-v1.zip 供开发使用。

开发环境需要 Windows x64、VS 2022 的 C++ 桌面开发组件、v143、Windows SDK 和 python.org 的 x64 CPython 3.13 至 3.15。安装位置特殊时将 VOIP_PYTHON_HOME 设为含 python.exe 的目录。建议把仓库解压到较短的本地路径。

在仓库根目录双击 `build-voip.cmd` 默认生成 Release。PowerShell 也可按需选择以下命令。

```powershell
.\build-voip.cmd Release
.\build-voip.cmd Debug
.\build-voip.cmd Both
```

首次构建从私库读取固定版本的 SDL2 和 FFmpeg 开发包，用 SHA-256 校验，再解压仓库自带的 PJSIP 并编译所选配置。自动下载只使用 Git 中已有的 GitHub 凭据。离线或下载失败时，从上述 Release 手动下载 `voip-sdk-v1.zip`，原样放到 `deliverables/unified/` 再运行。已有依赖冲突时先备份，或使用新的源码目录。

- Release 同时生成 `deliverables/unified/VoIP-unified-win64.zip`，可整包交给另一台电脑。Debug 只供安装开发环境的本机调试。
- MSBuild 实时显示文件名，日志追加到 `deliverables/unified/build-Release.log` 或 `build-Debug.log`。失败时先看第一处 error。再次运行会复用已编译的依赖。
- VS 用户先运行 `.\build-voip.cmd Both` 再用 VoIP.sln 切换配置。仅准备依赖可追加 `--deps-only`。无人值守时设环境变量 VOIP_NO_PAUSE=1。



## 两台电脑直接联调

1. 双方完整解压运行包，运行 VoIP.exe。运行包附带独立 Python 环境，不需要安装 Python 或手动执行命令。
2. 其中一人输入用户名，点“使用本机地址”并确认选择的局域网 IPv4 正确。保持“自动启动 SIP 服务器”勾选，点“注册并进入”。把通话窗口标题中的地址和端口发给另一人。
3. 另一人填写不同的用户名以及收到的地址和端口，保持默认勾选直接注册。只有地址属于当前电脑时才会尝试启动代理。输对方用户名即可互拨。
4. 关闭提供服务的客户端会停止其启动的代理。已有服务器可取消勾选后直接连接。单机测试时两个实例都填 127.0.0.1。仅适用于可信实验网络。

默认开启视频通话。双方使用同一程序，填写不同的用户名和相同的服务器地址及端口。需要纯语音时，在拨号或接听前切到“视频 关”，或用 `VoIP.exe --audio` 启动。

用 VS 2022 打开 [VoIP.sln](vs2022/VoIP.sln) 后，x64 的 Debug 和 Release 都默认启动视频版。按 F5 进入注册表单。输出在 `vs2022/bin/Debug` 和 `vs2022/bin/Release`，与运行包分开。原 A/B 模式继续使用 [GuiUA.sln](../gui/vs2022/GuiUA.sln)。

## 实现

- local_server.h 负责挑选本机私网 IPv4、后台拉起代理、等待就绪和退出回收。程序只在点击注册后处理启动。子进程隶属于启动它的 Windows 作业对象，拥有者退出时随之停止。
- host.py 复用原 sipproxy.py，在指定 IPv4 和 UDP 端口上独占绑定。已占用时尝试连接已有服务，不抢占监听权。集成模式限制信令转发到当前已登记的终端，要求 Contact 与来源地址和端口一致。媒体仍然直连，不适用于跨 NAT 的地址改写场景。
- server_runtime.py 从标准 Windows x64 CPython 安装目录打包专用运行环境及许可证。程序通过自身目录定位它，不依赖用户 PATH。

- `login.rc` 定义启动表单，`endpoint.h` 校验输入、解析 IPv4 和选择到代理的出站网卡。注册服务器和出站代理共用同一个 SIP 地址，账号域与原实验代理的默认配置一致。
- `unified.cpp` 实现注册、取消、超时重试和用户名拨号。它在新的编译单元内引入原客户端源文件，将旧程序入口改名，复用 PJSUA 初始化、媒体回调、通话控件和默认视频设置。
- 两端启动的是相同二进制。SIP 和 RTP 绑定端口传入 0，由系统和 PJMEDIA 分配空闲端口。分析抓包时读取 REGISTER 的 Contact 和每通电话的 SDP，不能套用旧端口号。
- 已登录用户可直接拨对方用户名，也可以使用 `sip:用户名@example.com`。统一入口使用代理注册模式，保留原始客户端供无代理或特殊网络参数场景使用。

## 旧版手动构建与回环测试（可选）

在工作区根目录使用 Windows x64、VS 2022 C++ 生成工具、Windows SDK 和 python.org 提供的 Windows x64 CPython 3.13 至 3.15。若无法自动检测安装位置，可将 VOIP_PYTHON_HOME 指向该 Python 的安装根目录，VS 工程可用 HostPython 属性指定构建时的解释器。需要已经编译的视频版 PJSIP 2.18 及 SDL2、FFmpeg 6 开发包。请先按[根目录说明](../../README.md)准备视频依赖。从私库 v0.2.0 Release 下载 voip-win64.zip 并另存为 deliverables/voip-win64-local.zip，保留压缩格式。默认从 `deliverables/voip-win64-local.zip` 取原有运行库和许可证。也可用 `--video-dir` 和 `--runtime` 指向兼容的视频构建目录及 v0.2.0 运行包。

```powershell
python -B deliverables/unified/build.py
python -B deliverables/unified/build.py --test
python -B deliverables/unified/tests/smoke.py --host
python -B deliverables/unified/tests/smoke.py
```

`--test` 生成隐藏测试程序和配套运行环境到 obj/test/，不覆盖正式程序。测试使用回环代理和两个隐藏窗口，在表单中模拟错误参数、取消、超时与重新注册。加 --host 时首个客户端提供服务，第二个自动复用已有代理，退出后验证端口释放。不加该参数时使用独立回环代理，保存首次发出的 SDP 并回复 486，以检查音视频端口和 H.264。随后两端关闭视频并交换主叫，分两轮用不同频率的测试音验证双向收发。日志、表单离屏渲染及四份接收录音保存在 `obj/loop-*/`，不进运行包。测试不打开真实麦克风或摄像头。实际网络和真人视频仍需两台机器核对。
