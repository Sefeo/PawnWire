// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
// Included after the Windows SDK wrapper. Also exercised by two small native processes.
#include <string>
#include <cstdint>

namespace PawnWire::Storage
{
using Path=std::wstring;
using Bytes=std::int64_t;
constexpr Bytes StoreLimit=2ll<<30;
constexpr Bytes HistoryLimit=32ll<<20;
constexpr DWORD DeleteAccess=0x10000;
constexpr DWORD ShareAll=FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE;
enum class Result { Ok, Quota, Space, Unknown, Busy, Identity, Permission, Conflict, IO };

inline Result FileError(DWORD Error=::GetLastError())
{
    switch (Error)
    {
    case ERROR_SHARING_VIOLATION: case ERROR_BUSY: return Result::Busy;
    case ERROR_ACCESS_DENIED: return Result::Permission;
    case ERROR_ALREADY_EXISTS: case ERROR_FILE_EXISTS: return Result::Conflict;
    case ERROR_FILE_INVALID: return Result::Identity;
    default: return Result::IO;
    }
}

inline bool Plain(const wchar_t* Name)
{
    return !(::GetFileAttributesW(Name)&FILE_ATTRIBUTE_REPARSE_POINT);
}
inline bool Removable(const wchar_t* Name)
{
    return !(::GetFileAttributesW(Name)&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT|FILE_ATTRIBUTE_READONLY));
}
inline bool Missing(const wchar_t* Name)
{
    return ::GetFileAttributesW(Name)==INVALID_FILE_ATTRIBUTES && ::GetLastError()==ERROR_FILE_NOT_FOUND;
}
inline bool NewFolder(const wchar_t* Name) { return ::CreateDirectoryW(Name,nullptr)!=0; }

struct Handle
{
    HANDLE Value;
    explicit Handle(HANDLE In):Value(In) {}
    Handle(const Handle&)=delete;
    HANDLE Take() { const auto H=Value; Value=INVALID_HANDLE_VALUE; return H; }
    ~Handle(){ if (Value && Value!=INVALID_HANDLE_VALUE) ::CloseHandle(Value); }
};

// Use the directory's volume and file ID so aliases and Windows sessions agree.
struct Guard
{
    HANDLE Mutex=nullptr;
    bool Locked=false;
    explicit Guard(const Path& Root)
    {
        Handle Dir(::CreateFileW(Root.c_str(),FILE_READ_ATTRIBUTES,ShareAll,nullptr,OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS|FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
        BY_HANDLE_FILE_INFORMATION Id{};
        if (!::GetFileInformationByHandle(Dir.Value,&Id) || (Id.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT)) return;
        wchar_t Name[96];
        swprintf_s(Name,L"Global\\PawnWire_Store_%08lx_%08lx%08lx",Id.dwVolumeSerialNumber,Id.nFileIndexHigh,Id.nFileIndexLow);
        Mutex=::CreateMutexW(nullptr,0,Name);
        if (!Mutex) return;
        const DWORD Wait=::WaitForSingleObject(Mutex,500);
        Locked=Wait==WAIT_OBJECT_0 || Wait==WAIT_ABANDONED;
    }
    Guard(const Guard&)=delete;
    ~Guard(){ if (Locked) ::ReleaseMutex(Mutex); if (Mutex) ::CloseHandle(Mutex); }
};

struct Prefix
{
    std::uint32_t Magic=0x31525750, Kind=0; // PWR1, 1 checkpoint or 2 reservation only or 3 recent history
    unsigned char Generation[16]{};
    struct Slot
    {
        unsigned char Generation[16]{};
        Bytes Ceiling=0;
        std::uint32_t Length=32, Crc=0;
    } Reservation;
};
static_assert(sizeof(Prefix)==56 && offsetof(Prefix,Reservation)==24);

inline std::uint32_t Checksum(const Prefix& P)
{
    std::uint32_t V=~0u;
    const auto* Raw=reinterpret_cast<const unsigned char*>(&P);
    for (size_t I=0; I<sizeof(P)-4; ++I)
    {
        V^=Raw[I];
        for (int Bit=0; Bit<8; ++Bit) V=(V>>1)^((V&1) ? 0xedb88320u : 0u);
    }
    return ~V;
}
inline bool At(HANDLE File,Bytes Pos)
{
    LARGE_INTEGER Offset{};
    Offset.QuadPart=Pos;
    return ::SetFilePointerEx(File,Offset,nullptr,FILE_BEGIN)!=0;
}
inline bool Write(HANDLE File,const void* Data,DWORD Size)
{
    DWORD Written=0;
    return ::WriteFile(File,Data,Size,&Written,nullptr) && Written==Size;
}

inline bool ReadLive(const Path& File,Bytes& Ceiling,bool& History)
{
    Handle Probe(::CreateFileW(File.c_str(),FILE_APPEND_DATA,ShareAll,nullptr,OPEN_EXISTING,FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
    if (Probe.Value!=INVALID_HANDLE_VALUE)
    {
        // A dead owner's reservation is void. Its history still counts, across projects.
        Handle Reader(::CreateFileW(File.c_str(),GENERIC_READ,ShareAll,nullptr,OPEN_EXISTING,FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
        Prefix P;
        DWORD N=0;
        if (!::ReadFile(Reader.Value,&P,8,&N,nullptr)) return false;
        History=N!=8 || P.Magic!=Prefix{}.Magic || (P.Kind!=1 && P.Kind!=2);
        return true;
    }
    const DWORD Error=::GetLastError();
    if (Error==ERROR_FILE_NOT_FOUND) return true;
    if (Error!=ERROR_SHARING_VIOLATION) return false;
    Handle Reader(::CreateFileW(File.c_str(),GENERIC_READ,ShareAll,nullptr,OPEN_EXISTING,FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
    Prefix P;
    DWORD N=0;
    if (!::ReadFile(Reader.Value,&P,sizeof(P),&N,nullptr) || N!=sizeof(P) || P.Magic!=Prefix{}.Magic ||
        (P.Kind!=1 && P.Kind!=2 && P.Kind!=3) || P.Reservation.Length!=sizeof(P.Reservation) ||
        memcmp(P.Generation,P.Reservation.Generation,16) || P.Reservation.Crc!=Checksum(P) ||
        P.Reservation.Ceiling<Bytes(sizeof(P)) || P.Reservation.Ceiling>StoreLimit) return false;
    History=P.Kind==3;
    Ceiling=P.Reservation.Ceiling;
    return true;
}

struct Totals
{
    Bytes Actual=0, Held=0, Own=0, Foreign=0, Safety=0;
    HANDLE Files[3]{};
    bool Owned(const Path& Name) const
    {
        Handle Entry(::CreateFileW(Name.c_str(),0,ShareAll,nullptr,OPEN_EXISTING,FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
        BY_HANDLE_FILE_INFORMATION A{},B{};
        if (!::GetFileInformationByHandle(Entry.Value,&A) || A.nNumberOfLinks!=1) return false;
        for (HANDLE File:Files)
            if (File && ::GetFileInformationByHandle(File,&B) && A.dwVolumeSerialNumber==B.dwVolumeSerialNumber &&
                A.nFileIndexHigh==B.nFileIndexHigh && A.nFileIndexLow==B.nFileIndexLow) return true;
        return false;
    }
};

inline Result Scan(const Path& Dir,const Path& Request,Totals& Sum,int Depth=0)
{
    if (Depth>16) return Result::Unknown;
    // Probe before enumeration. An owner dying afterwards is still charged its ceiling.
    Bytes Local=0,Ceiling=0;
    bool History=false;
    if (Depth==1 && !ReadLive(Dir+L"\\journal.bin",Ceiling,History)) return Result::Unknown;
    WIN32_FIND_DATAW Entry{};
    HANDLE Search=::FindFirstFileW((Dir+L"\\*").c_str(),&Entry);
    if (Search==INVALID_HANDLE_VALUE) return Result::Unknown;
    struct Closer { HANDLE H; ~Closer(){ ::FindClose(H); } } Close{Search};
    do
    {
        if (!wcscmp(Entry.cFileName,L".") || !wcscmp(Entry.cFileName,L"..")) continue;
        if (Entry.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT) return Result::Identity;
        const Path Child=Dir+L"\\"+Entry.cFileName;
        if (Entry.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)
        {
            const auto Status=Scan(Child,Request,Sum,Depth+1);
            if (Status!=Result::Ok) return Status;
            continue;
        }
        if (Entry.nFileSizeHigh || Entry.nFileSizeLow>StoreLimit-Sum.Actual) return Result::Quota;
        Sum.Actual+=Entry.nFileSizeLow;
        Local+=Entry.nFileSizeLow;
        if (Dir==Request && Sum.Owned(Child)) Sum.Own+=Entry.nFileSizeLow;
    } while (::FindNextFileW(Search,&Entry));
    if (::GetLastError()!=ERROR_NO_MORE_FILES) return Result::Unknown;
    if (History) Sum.Safety+=Dir!=Request && Ceiling>Local ? Ceiling : Local;
    if (Dir==Request) Sum.Foreign=Local-Sum.Own;
    if (Dir!=Request && Ceiling>Local) Sum.Held+=Ceiling-Local;
    return Sum.Held>StoreLimit ? Result::Quota : Result::Ok;
}

// Remember identities from discovery, not just the spelling of a path.
struct FileId
{
    DWORD Volume=0, High=0, Low=0;
    bool operator==(const FileId&) const=default;
    Result Load(HANDLE H,bool Folder)
    {
        BY_HANDLE_FILE_INFORMATION Info{};
        if (!::GetFileInformationByHandle(H,&Info)) return FileError();
        if ((Info.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT) ||
            bool(Info.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)!=Folder ||
            (!Folder && Info.nNumberOfLinks!=1)) return Result::Identity;
        Volume=Info.dwVolumeSerialNumber;
        High=Info.nFileIndexHigh;
        Low=Info.nFileIndexLow;
        return Result::Ok;
    }
    Result Inspect(const Path& Name,bool Folder)
    {
        Handle H(::CreateFileW(Name.c_str(),FILE_READ_ATTRIBUTES,ShareAll,nullptr,OPEN_EXISTING,
            FILE_FLAG_OPEN_REPARSE_POINT|FILE_FLAG_BACKUP_SEMANTICS,nullptr));
        return H.Value==INVALID_HANDLE_VALUE ? FileError() : Load(H.Value,Folder);
    }
    Result Check(HANDLE H,bool Folder=false) const
    {
        FileId Current;
        const Result Status=Current.Load(H,Folder);
        return Status==Result::Ok && Current!=*this ? Result::Identity : Status;
    }
};

enum class Blocks { None, Part, Final };
struct Candidate
{
    FileId Parent, Journal, Source;
    Blocks DataName=Blocks::None;
    Path SourcePath(const Path& Folder) const
    {
        return Folder+(DataName==Blocks::Part ? L"\\blocks.bin.part" : L"\\blocks.bin");
    }
    Result Inspect(const Path& Folder,Blocks Name)
    {
        DataName=Name;
        Result Status=Parent.Inspect(Folder,true);
        if (Status==Result::Ok) Status=Journal.Inspect(Folder+L"\\journal.bin",false);
        if (Status==Result::Ok && Name!=Blocks::None) Status=Source.Inspect(SourcePath(Folder),false);
        return Status;
    }
};

inline Result ReadAt(HANDLE File,Bytes Offset,void* Buffer,DWORD Count)
{
    DWORD Got=0;
    if (!At(File,Offset) || !::ReadFile(File,Buffer,Count,&Got,nullptr)) return FileError();
    return Got==Count ? Result::Ok : Result::Identity;
}

// A bounded look at a journal which nobody holds. A lease shares only reading, so the first open fails on one.
template<class Visitor>
inline Result Look(const Path& File,Visitor Visit)
{
    Handle Probe(::CreateFileW(File.c_str(),FILE_APPEND_DATA,ShareAll,nullptr,OPEN_EXISTING,FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
    if (Probe.Value==INVALID_HANDLE_VALUE) return FileError();
    Handle Reader(::CreateFileW(File.c_str(),GENERIC_READ,ShareAll,nullptr,OPEN_EXISTING,FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
    if (Reader.Value==INVALID_HANDLE_VALUE) return FileError();
    return Visit([&](Bytes Offset,void* Buffer,DWORD Count){ return ReadAt(Reader.Value,Offset,Buffer,Count); });
}

struct Reservation
{
    Path Root, Folder;
    Prefix Header;
    Bytes Granted=0;
    HANDLE File=nullptr;
    Handle Source{INVALID_HANDLE_VALUE};
    bool Released=false;
    ~Reservation() { if (File) Close(); }
    bool Open() const { return File!=nullptr; }
    Result Read(Bytes Offset,void* Buffer,DWORD Size) const { return ReadAt(File,Offset,Buffer,Size); }

    // Expected generation comes from discovery. Validate only the bounded first frame
    // under the store guard. Replay and publication must run outside it.
    template<class Validator>
    Result Claim(const Candidate& Expected,const void* Generation,Validator Validate)
    {
        if (Released || File || Directory.Value!=INVALID_HANDLE_VALUE || Source.Value!=INVALID_HANDLE_VALUE)
            return Result::Conflict;
        Guard Lock(Root);
        if (!Lock.Locked) return Result::Busy;
        const Path Name=Folder+L"\\journal.bin";
        Handle Owner(::CreateFileW(Name.c_str(),GENERIC_READ|GENERIC_WRITE|DeleteAccess,
            FILE_SHARE_READ,nullptr,OPEN_EXISTING,FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
        if (Owner.Value==INVALID_HANDLE_VALUE) return FileError();
        Prefix P;
        auto ReadFrame=[&](Bytes Offset,void* Buffer,DWORD Count){ return ReadAt(Owner.Value,Offset,Buffer,Count); };
        Result Status=ReadFrame(0,&P,sizeof(P));
        if (Status!=Result::Ok) return Status;
        if (P.Magic!=Prefix{}.Magic || (P.Kind!=1 && P.Kind!=3) || memcmp(P.Generation,Generation,16)) return Result::Identity;
        Handle Pin(::CreateFileW(Folder.c_str(),FILE_READ_ATTRIBUTES,FILE_SHARE_READ|FILE_SHARE_WRITE,
            nullptr,OPEN_EXISTING,FILE_FLAG_BACKUP_SEMANTICS|FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
        if (Pin.Value==INVALID_HANDLE_VALUE) return FileError();
        Status=Expected.Parent.Check(Pin.Value,true);
        if (Status==Result::Ok) Status=Expected.Journal.Check(Owner.Value);
        FileId Current;
        if (Status==Result::Ok) Status=Current.Inspect(Name,false);
        if (Status!=Result::Ok) return Status;
        if (Current!=Expected.Journal) return Result::Identity;
        Handle Input(INVALID_HANDLE_VALUE);
        if (Expected.DataName!=Blocks::None)
        {
            Input.Value=::CreateFileW(Expected.SourcePath(Folder).c_str(),GENERIC_READ|DeleteAccess,
                FILE_SHARE_READ,nullptr,OPEN_EXISTING,FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
            if (Input.Value==INVALID_HANDLE_VALUE) return FileError();
            Status=Expected.Source.Check(Input.Value);
            if (Status!=Result::Ok) return Status;
        }
        Status=Validate(P,ReadFrame);
        if (Status!=Result::Ok) return Status;
        P.Reservation={};
        memcpy(P.Reservation.Generation,P.Generation,16);
        P.Reservation.Ceiling=sizeof(P);
        P.Reservation.Crc=Checksum(P);
        if (!At(Owner.Value,offsetof(Prefix,Reservation)) ||
            !Write(Owner.Value,&P.Reservation,sizeof(P.Reservation))) return Result::IO;
        File=Owner.Take();
        Directory.Value=Pin.Take();
        Source.Value=Input.Take();
        Data=Source.Value==INVALID_HANDLE_VALUE ? nullptr : Source.Value;
        Header=P;
        Granted=sizeof(P);
        Invalid=false;
        return Result::Ok;
    }
    void Release()
    {
        if (Released) return;
        if (File)
        {
            Guard Lock(Root);
            Close();
        }
        Reset();
    }
private:
    void Reset()
    {
        Released=true;
        Granted=0;
        Data=Manifest=nullptr;
        if (Source.Value!=INVALID_HANDLE_VALUE) ::CloseHandle(Source.Take());
        Unpin();
    }
    void Close()
    {
        ::CloseHandle(File);
        File=nullptr;
    }
public:
    Result Retire()
    {
        if (!File) return Result::Ok;
        Guard Lock(Root);
        if (!Lock.Locked) return Result::Busy;
        // UE 5.7 targets a pre-RS1 NTDDI, hiding this SDK enum name. The ABI
        // value is fixed. Older file systems can still reject it at runtime.
        constexpr auto Extended=static_cast<FILE_INFO_BY_HANDLE_CLASS>(21);
#if NTDDI_VERSION >= NTDDI_WIN10_RS1
        static_assert(Extended==FileDispositionInfoEx);
#endif
        FILE_DISPOSITION_INFO_EX Remove{FILE_DISPOSITION_FLAG_DELETE|FILE_DISPOSITION_FLAG_POSIX_SEMANTICS};
        if (!::SetFileInformationByHandle(File,Extended,&Remove,sizeof(Remove)))
        {
            const DWORD Error=::GetLastError();
            if (Error!=ERROR_INVALID_PARAMETER && Error!=ERROR_NOT_SUPPORTED && Error!=ERROR_INVALID_FUNCTION)
                return FileError(Error);
            FILE_DISPOSITION_INFO Info{1};
            if (!::SetFileInformationByHandle(File,FileDispositionInfo,&Info,sizeof(Info))) return FileError();
        }
        Close();
        Reset();
        return Result::Ok;
    }
    bool Append(Bytes Offset,const void* Buffer,DWORD Size,Bytes& End)
    {
        if (!At(File,Offset)) return false;
        DWORD Written=0;
        const bool Ok=::WriteFile(File,Buffer,Size,&Written,nullptr)!=0;
        End=Offset+Written;
        return Ok && Written==Size;
    }
    HANDLE Data=nullptr, Manifest=nullptr;
    Handle Directory{INVALID_HANDLE_VALUE};
    void Unpin()
    {
        if (Directory.Value!=INVALID_HANDLE_VALUE) ::CloseHandle(Directory.Value);
        Directory.Value=INVALID_HANDLE_VALUE;
    }
    bool Invalid=false;
    Result Grow(Bytes Need,Bytes Limit,Bytes FreeOverride=-1)
    {
        if (Released) return Result::Conflict;
        // History owns just the journal. Every completed slot becomes foreign to
        // the next request, even if the new slot has exactly the same length.
        const bool History=Header.Kind==3;
        if (!History && Need<=Granted) return Result::Ok;
        if (Invalid) return Result::Unknown;
        Guard Lock(Root);
        if (!Lock.Locked) return Result::Busy;
        Totals Sum;
        Sum.Files[0]=File;
        Sum.Files[1]=Data;
        Sum.Files[2]=Manifest;
        const auto Status=Scan(Root,Folder,Sum);
        if (Status!=Result::Ok) return Status;
        Bytes Room=Limit-Sum.Actual-Sum.Held;
        if (History && HistoryLimit-Sum.Safety<Room) Room=HistoryLimit-Sum.Safety;
        if (Room<0 || Need>Room+Sum.Own) return Result::Quota;
        ULARGE_INTEGER Available{};
        if (!::GetDiskFreeSpaceExW(Root.c_str(),&Available,nullptr,nullptr)) return Result::Unknown;
        const Bytes Free=FreeOverride<0 ? Bytes(Available.QuadPart) : FreeOverride;
        if (Free<Sum.Held || Need>Free-Sum.Held+Sum.Own) return Result::Space;
        const Bytes Budget=Room<Free-Sum.Held ? Room : Free-Sum.Held;
        // Each step scans the whole store. It grows with the clip, so that a long one does not scan every 64 KiB.
        const Bytes Half=Need/2, Step=Half<65536 ? 65536 : Half>1048576 ? 1048576 : Half;
        const Bytes Next=History ? Need : Need+Step<Budget+Sum.Own ? Need+Step : Budget+Sum.Own;
        const bool First=!File;
        if (First)
        {
            Directory.Value=::CreateFileW(Folder.c_str(),FILE_READ_ATTRIBUTES,FILE_SHARE_READ|FILE_SHARE_WRITE,
                nullptr,OPEN_EXISTING,FILE_FLAG_BACKUP_SEMANTICS|FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
            BY_HANDLE_FILE_INFORMATION Info{};
            if (!::GetFileInformationByHandle(Directory.Value,&Info) || Info.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT)
                return Result::Identity;
            File=::CreateFileW((Folder+L"\\journal.bin").c_str(),GENERIC_READ|GENERIC_WRITE|DeleteAccess,
                FILE_SHARE_READ,nullptr,CREATE_NEW,FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
            if (File==INVALID_HANDLE_VALUE) { File=nullptr; return FileError(); }
            memcpy(Header.Reservation.Generation,Header.Generation,16);
        }
        if (!Mark(Next+Sum.Foreign,First ? 0 : offsetof(Prefix,Reservation))) return Result::Unknown;
        Granted=Next;
        return Result::Ok;
    }
    // Gives back what a finished write no longer needs. Others count the larger of the ceiling and the real files, so
    // nothing has to be scanned. If the guard is busy, the higher ceiling stays until the next time.
    Result Lower(Bytes Ceiling)
    {
        if (!File || Invalid) return Result::Unknown;
        if (Header.Reservation.Ceiling<=Ceiling) return Result::Ok;
        Guard Lock(Root);
        if (!Lock.Locked) return Result::Busy;
        if (!Mark(Ceiling,offsetof(Prefix,Reservation))) return Result::Unknown;
        Granted=Ceiling;
        return Result::Ok;
    }
private:
    // Only under the guard. Another process reads this in its own scan, and refuses the store if it is half written.
    bool Mark(Bytes Ceiling,DWORD Offset)
    {
        Header.Reservation.Ceiling=Ceiling;
        Header.Reservation.Crc=Checksum(Header);
        // Synchronous positioned writes move the cursor. Append always seeks independently.
        Invalid=!At(File,Offset) || !Write(File,reinterpret_cast<unsigned char*>(&Header)+Offset,sizeof(Header)-Offset);
        return !Invalid;
    }
};
}
