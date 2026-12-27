// audiocap: captures what the PC is playing (WASAPI loopback of the default output device)
// and writes 48 kHz stereo signed 16-bit little-endian PCM to stdout. Gaps (no sound playing)
// are filled with silence so the stream stays continuous and in sync with the video.
// Usage: audiocap.exe            -> raw PCM on stdout until stdin/stdout closes
//        audiocap.exe --format   -> prints "<rate> <channels>" of the device mix format
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

static class AudioCap
{
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumeratorCo { }

    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceEnumerator
    {
        int EnumAudioEndpoints(int dataFlow, int stateMask, out IntPtr devices);
        int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice device);
    }

    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDevice
    {
        int Activate(ref Guid iid, int clsCtx, IntPtr activationParams, [MarshalAs(UnmanagedType.IUnknown)] out object iface);
    }

    [ComImport, Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioClient
    {
        int Initialize(int shareMode, int streamFlags, long bufferDuration, long periodicity, IntPtr format, IntPtr sessionGuid);
        int GetBufferSize(out uint frames);
        int GetStreamLatency(out long latency);
        int GetCurrentPadding(out uint padding);
        int IsFormatSupported(int shareMode, IntPtr format, out IntPtr closest);
        int GetMixFormat(out IntPtr format);
        int GetDevicePeriod(out long defPeriod, out long minPeriod);
        int Start();
        int Stop();
        int Reset();
        int SetEventHandle(IntPtr handle);
        int GetService(ref Guid iid, [MarshalAs(UnmanagedType.IUnknown)] out object service);
    }

    [ComImport, Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioCaptureClient
    {
        int GetBuffer(out IntPtr data, out uint frames, out uint flags, out ulong devPos, out ulong qpcPos);
        int ReleaseBuffer(uint frames);
        int GetNextPacketSize(out uint frames);
    }

    const int AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000;
    const int AUDCLNT_BUFFERFLAGS_SILENT = 0x2;
    const int OUT_RATE = 48000, OUT_CH = 2;

    static void Check(int hr, string what) { if (hr < 0) throw new Exception(what + " failed: 0x" + hr.ToString("X8")); }

    static int Main(string[] args)
    {
        try { return Run(args); }
        catch (IOException) { return 0; }            // stdout closed by the reader: normal stop
        catch (Exception e) { Console.Error.WriteLine("audiocap: " + e.Message); return 1; }
    }

    static int Run(string[] args)
    {
        var en = (IMMDeviceEnumerator)new MMDeviceEnumeratorCo();
        IMMDevice dev; Check(en.GetDefaultAudioEndpoint(0 /*eRender*/, 0 /*eConsole*/, out dev), "GetDefaultAudioEndpoint");
        Guid iidClient = typeof(IAudioClient).GUID; object o;
        Check(dev.Activate(ref iidClient, 23 /*CLSCTX_ALL*/, IntPtr.Zero, out o), "Activate");
        var client = (IAudioClient)o;
        IntPtr fmtPtr; Check(client.GetMixFormat(out fmtPtr), "GetMixFormat");
        // WAVEFORMATEX(TENSIBLE): wFormatTag(2) nChannels(2) nSamplesPerSec(4) nAvgBytesPerSec(4) nBlockAlign(2) wBitsPerSample(2) cbSize(2) [Samples(2) mask(4) SubFormat(16)]
        int tag = Marshal.ReadInt16(fmtPtr, 0);
        int ch = Marshal.ReadInt16(fmtPtr, 2);
        int rate = Marshal.ReadInt32(fmtPtr, 4);
        int bits = Marshal.ReadInt16(fmtPtr, 14);
        bool isFloat = tag == 3 || (tag == unchecked((short)0xFFFE) && Marshal.ReadInt32(fmtPtr, 24) == 3);
        if (args.Length > 0 && args[0] == "--format") { Console.WriteLine(rate + " " + ch + " " + bits + (isFloat ? " float" : " int")); return 0; }
        if (!(isFloat && bits == 32) && bits != 16) throw new Exception("unsupported mix format: bits=" + bits);

        Check(client.Initialize(0 /*shared*/, AUDCLNT_STREAMFLAGS_LOOPBACK, 200 * 10000L, 0, fmtPtr, IntPtr.Zero), "Initialize");
        Guid iidCap = typeof(IAudioCaptureClient).GUID;
        Check(client.GetService(ref iidCap, out o), "GetService");
        var cap = (IAudioCaptureClient)o;
        Check(client.Start(), "Start");

        var stdout = Console.OpenStandardOutput();
        // Stop when the parent closes our stdin (or dies).
        var watcher = new Thread(() => { try { Console.OpenStandardInput().Read(new byte[1], 0, 1); } catch { } Environment.Exit(0); });
        watcher.IsBackground = true; watcher.Start();

        double ratio = (double)rate / OUT_RATE;     // simple resampler (linear) if device isn't 48 kHz
        double srcPos = 0; float lastL = 0, lastR = 0;
        var sw = Stopwatch.StartNew();
        long written = 0;                            // output frames written
        var outBuf = new byte[OUT_RATE * OUT_CH * 4];

        while (true)
        {
            Thread.Sleep(5);
            uint packet; Check(cap.GetNextPacketSize(out packet), "GetNextPacketSize");
            while (packet > 0)
            {
                IntPtr data; uint frames, flags; ulong p1, p2;
                Check(cap.GetBuffer(out data, out frames, out flags, out p1, out p2), "GetBuffer");
                int n = 0;
                bool silent = (flags & AUDCLNT_BUFFERFLAGS_SILENT) != 0;
                // resample/downmix frames -> outBuf
                double avail = frames;
                while (srcPos < avail)
                {
                    int i = (int)srcPos; float l, r;
                    if (silent) { l = 0; r = 0; }
                    else
                    {
                        l = Sample(data, i, 0, ch, bits, isFloat);
                        r = ch > 1 ? Sample(data, i, 1, ch, bits, isFloat) : l;
                    }
                    lastL = l; lastR = r;
                    if (n + 4 > outBuf.Length) break;
                    PutS(outBuf, n, l); PutS(outBuf, n + 2, r); n += 4;
                    srcPos += ratio;
                }
                srcPos -= avail;
                Check(cap.ReleaseBuffer(frames), "ReleaseBuffer");
                if (n > 0) { stdout.Write(outBuf, 0, n); written += n / 4; }
                Check(cap.GetNextPacketSize(out packet), "GetNextPacketSize");
            }
            // Nothing playing: WASAPI delivers no packets, so pad with silence to keep real time.
            long due = (long)(sw.Elapsed.TotalSeconds * OUT_RATE);
            long gap = due - written - OUT_RATE / 50;   // allow 20 ms of jitter before padding
            if (gap > 0)
            {
                int frames = (int)Math.Min(gap, OUT_RATE / 10);
                Array.Clear(outBuf, 0, frames * 4);
                stdout.Write(outBuf, 0, frames * 4); written += frames;
            }
            stdout.Flush();
        }
    }

    static float Sample(IntPtr data, int frame, int c, int ch, int bits, bool isFloat)
    {
        if (isFloat) { var b = new byte[4]; Marshal.Copy(data + (frame * ch + c) * 4, b, 0, 4); return BitConverter.ToSingle(b, 0); }
        return Marshal.ReadInt16(data, (frame * ch + c) * 2) / 32768f;
    }
    static void PutS(byte[] buf, int off, float v)
    {
        int s = (int)Math.Round(Math.Max(-1f, Math.Min(1f, v)) * 32767f);
        buf[off] = (byte)(s & 0xFF); buf[off + 1] = (byte)((s >> 8) & 0xFF);
    }
}
