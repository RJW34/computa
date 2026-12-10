// ComputaTray.cs - Pre-compiled native Win32 / WinForms interop assembly for computa tray.
// Compiled into abso/tray/ComputaTray.dll by build.py using Windows' built-in .NET 4.x csc.exe.
// Eliminates repeated runtime Add-Type csc.exe spawns during tray cold start.

using System;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;

public static class DwmHelper
{
    [DllImport("dwmapi.dll")]
    public static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    [DllImport("dwmapi.dll")]
    public static extern int DwmExtendFrameIntoClientArea(IntPtr hwnd, ref MARGINS pMarInset);

    [StructLayout(LayoutKind.Sequential)]
    public struct MARGINS
    {
        public int cxLeftWidth;
        public int cxRightWidth;
        public int cyTopHeight;
        public int cyBottomHeight;
    }

    public static void SetRoundedCorners(IntPtr hwnd, int preference)
    {
        DwmSetWindowAttribute(hwnd, 33, ref preference, sizeof(int));
    }

    public static void SetDarkMode(IntPtr hwnd)
    {
        int value = 1;
        DwmSetWindowAttribute(hwnd, 20, ref value, sizeof(int));
    }

    public static void SetBorderColor(IntPtr hwnd, int colorRef)
    {
        DwmSetWindowAttribute(hwnd, 34, ref colorRef, sizeof(int));
    }

    public static void EnableShadow(IntPtr hwnd)
    {
        MARGINS margins = new MARGINS
        {
            cxLeftWidth = 1,
            cxRightWidth = 1,
            cyTopHeight = 1,
            cyBottomHeight = 1
        };
        DwmExtendFrameIntoClientArea(hwnd, ref margins);
    }
}

public static class TrayProcessPriority
{
    [DllImport("ntdll.dll")]
    private static extern int NtSetInformationProcess(IntPtr process, int infoClass, ref int value, int length);

    public static void RestoreNormalDiskAndMemory()
    {
        IntPtr self = new IntPtr(-1);
        int normalDisk = 2;
        int normalMemory = 5;
        NtSetInformationProcess(self, 33, ref normalDisk, sizeof(int));
        NtSetInformationProcess(self, 39, ref normalMemory, sizeof(int));
    }
}

public static class AbsoMci
{
    [DllImport("winmm.dll", CharSet = CharSet.Unicode)]
    public static extern int mciSendStringW(string command, StringBuilder buffer, int bufferSize, IntPtr callback);
}

public class IconHelper
{
    [DllImport("user32.dll", CharSet = CharSet.Auto)]
    public static extern bool DestroyIcon(IntPtr handle);
}

public class HotkeyMessageWindow : NativeWindow
{
    public event EventHandler<int> HotkeyPressed;
    private const int WM_HOTKEY = 0x0312;

    public HotkeyMessageWindow()
    {
        CreateParams cp = new CreateParams();
        this.CreateHandle(cp);
    }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == WM_HOTKEY)
        {
            int id = m.WParam.ToInt32();
            EventHandler<int> handler = HotkeyPressed;
            if (handler != null)
            {
                handler(this, id);
            }
        }
        base.WndProc(ref m);
    }
}

namespace ABSO
{
    public static class TrayDpi
    {
        [DllImport("user32.dll")]
        public static extern bool SetProcessDpiAwarenessContext(IntPtr dpiContext);

        [DllImport("user32.dll")]
        public static extern bool SetProcessDPIAware();
    }

    public static class PowerState
    {
        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern uint SetThreadExecutionState(uint esFlags);

        public const uint ES_CONTINUOUS = 0x80000000;
        public const uint ES_SYSTEM_REQUIRED = 0x00000001;
        public const uint ES_DISPLAY_REQUIRED = 0x00000002;
        public const uint ES_AWAKE = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED;
    }
}

namespace Abso.Tray
{
    public static class DisplaySettingsReader
    {
        private const int ENUM_CURRENT_SETTINGS = -1;

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Ansi)]
        public struct DEVMODE
        {
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmDeviceName;
            public short dmSpecVersion;
            public short dmDriverVersion;
            public short dmSize;
            public short dmDriverExtra;
            public int dmFields;
            public int dmPositionX;
            public int dmPositionY;
            public int dmDisplayOrientation;
            public int dmDisplayFixedOutput;
            public short dmColor;
            public short dmDuplex;
            public short dmYResolution;
            public short dmTTOption;
            public short dmCollate;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmFormName;
            public short dmLogPixels;
            public int dmBitsPerPel;
            public int dmPelsWidth;
            public int dmPelsHeight;
            public int dmDisplayFlags;
            public int dmDisplayFrequency;
            public int dmICMMethod;
            public int dmICMIntent;
            public int dmMediaType;
            public int dmDitherType;
            public int dmReserved1;
            public int dmReserved2;
            public int dmPanningWidth;
            public int dmPanningHeight;
        }

        [DllImport("user32.dll", CharSet = CharSet.Ansi)]
        private static extern bool EnumDisplaySettings(string deviceName, int modeNum, ref DEVMODE devMode);

        public static int GetCurrentRefreshRate(string deviceName)
        {
            DEVMODE mode = new DEVMODE();
            mode.dmSize = (short)Marshal.SizeOf(typeof(DEVMODE));
            return EnumDisplaySettings(deviceName, ENUM_CURRENT_SETTINGS, ref mode) ? mode.dmDisplayFrequency : 0;
        }
    }
}
