@echo off
rem build-m1.bat - 2026-12-13 (fw1 M2: the game order): builds m2.exe here (/MD, the NGX SDK lib of latewarp-test, fw_ngx.h of the v21-fw tree).
setlocal
tasklist | "%SystemRoot%\System32\findstr.exe" /i "ZenlessZoneZero.exe" >nul && (echo ZenlessZoneZero.exe is running - not building. & exit /b 3)
set "NoDefaultCurrentDirectoryInExePath="
set "MSVC=TOOLS_DIR\MSVC-2026\vs\VC\Tools\MSVC\14.52.37025"
set "SDKI=TOOLS_DIR\WinSDK-26100\microsoft.windows.sdk.cpp\c\Include\10.0.26100.0"
set "SDKL=TOOLS_DIR\WinSDK-26100\microsoft.windows.sdk.cpp.x64\c"
set "SDKB=TOOLS_DIR\WinSDK-26100\microsoft.windows.sdk.cpp\c\bin\10.0.26100.0\x64"
set "INCLUDE=%MSVC%\include;%SDKI%\ucrt;%SDKI%\um;%SDKI%\shared;%SDKI%\winrt"
set "LIB=%MSVC%\lib\x64;%SDKL%\um\x64;%SDKL%\ucrt\x64"
set "PATH=%MSVC%\bin\Hostx64\x64;%SDKB%;%PATH%"
set "NGX=WORK_DIR\latewarp-test\deps\Streamline\external\ngx-sdk"
cd /d "%~dp0"
if not exist obj mkdir obj
cl /nologo /std:c++20 /O2 /EHsc /MD /W3 /permissive- /D_CRT_SECURE_NO_WARNINGS /I "%NGX%\include" /I "LOADER_TREE\DirectX11\dx12\framewarp_ngx" m2.cpp /Fo:obj\ /Fe:m2.exe /link /NOLOGO "%NGX%\lib\Windows_x86_64\nvsdk_ngx_d.lib" advapi32.lib user32.lib version.lib || exit /b 1
echo Built m2.exe
