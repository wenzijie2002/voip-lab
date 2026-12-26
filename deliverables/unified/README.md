# VoIP 统一客户端

完成下方构建后，运行包在 `VoIP-unified-win64.zip`。完整解压后打开 `VoIP.exe`，本机已解压版本位于 `win64/`。配置和通话步骤见 [使用说明](使用说明.txt)。

默认开启视频通话。双方使用同一程序，填写不同的用户名和相同的服务器地址及端口。需要纯语音时，在拨号或接听前切到“视频 关”，或用 `VoIP.exe --audio` 启动。

用 VS 2022 打开 [VoIP.sln](vs2022/VoIP.sln) 后，x64 的 Debug 和 Release 都默认启动视频版。按 F5 进入注册表单。输出在 `vs2022/bin/Debug` 和 `vs2022/bin/Release`，与运行包分开。原 A/B 模式继续使用 [GuiUA.sln](../gui/vs2022/GuiUA.sln)。

## 实现

- `login.rc` 定义启动表单，`endpoint.h` 校验输入、解析 IPv4 和选择到代理的出站网卡。注册服务器和出站代理共用同一个 SIP 地址，账号域与原实验代理的默认配置一致。
- `unified.cpp` 实现注册、取消、超时重试和用户名拨号。它在新的编译单元内引入原客户端源文件，将旧程序入口改名，复用 PJSUA 初始化、媒体回调、通话控件和默认视频设置。
- 两端启动的是相同二进制。SIP 和 RTP 绑定端口传入 0，由系统和 PJMEDIA 分配空闲端口。分析抓包时读取 REGISTER 的 Contact 和每通电话的 SDP，不能套用旧端口号。
- 已登录用户可直接拨对方用户名，也可以使用 `sip:用户名@example.com`。统一入口使用代理注册模式，保留原始客户端供无代理或特殊网络参数场景使用。

## 重新构建

在工作区根目录使用 Windows x64、VS 2022 C++ 生成工具、Windows SDK 和 Python 3。需要已经编译的视频版 PJSIP 2.18 及 SDL2、FFmpeg 6 开发包。请先按[根目录说明](../../README.md)准备视频依赖。从私库 v0.2.0 Release 下载 voip-win64.zip 并另存为 deliverables/voip-win64-local.zip，保留压缩格式。默认从 `deliverables/voip-win64-local.zip` 取原有运行库和许可证。也可用 `--video-dir` 和 `--runtime` 指向兼容的视频构建目录及 v0.2.0 运行包。

```powershell
python -B deliverables/unified/build.py
python -B deliverables/unified/build.py --test
python -B deliverables/unified/tests/smoke.py
```

`--test` 只生成 `obj/test/test-client.exe`，不覆盖正式程序。测试使用回环代理和两个隐藏窗口，在表单中模拟错误参数、取消、超时与重新注册。代理接收双方首次发出的 SDP 并直接回复 486，以便检查音视频端口和 H.264。随后两端关闭视频并交换主叫，分两轮用不同频率的测试音验证双向收发。日志、表单离屏渲染及四份接收录音保存在 `obj/loop-*/`，不进运行包。测试不打开真实麦克风或摄像头。实际网络和真人视频仍需两台机器核对。
