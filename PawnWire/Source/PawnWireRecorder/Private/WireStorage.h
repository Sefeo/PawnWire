// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "Windows/WindowsHWrapper.h"
// windows.h renames it, and the recorder has a method of this name.
#undef LoadLibrary
#include "WireReservation.h"
#include "Misc/Crc.h"
#include "Misc/Paths.h"

namespace PawnWire
{
namespace Storage
{
using Inventory=TMap<FString,FileId>;
inline Result List(const Path& Folder,Inventory& Files,bool History=false)
{
    WIN32_FIND_DATAW Entry{};
    HANDLE Search=::FindFirstFileW((Folder+L"\\*").c_str(),&Entry);
    if (Search==INVALID_HANDLE_VALUE) return FileError();
    struct Closer { HANDLE H; ~Closer(){ ::FindClose(H); } } Close{Search};
    do
    {
        if (!wcscmp(Entry.cFileName,L".") || !wcscmp(Entry.cFileName,L"..")) continue;
        if (Files.Num()>=(History ? 38 : 7) || Entry.dwFileAttributes&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT))
            return Result::Identity;
        auto Status=Files.Add(Entry.cFileName).Inspect(Folder+L"\\"+Entry.cFileName,false);
        if (Status!=Result::Ok) return Status;
    } while (::FindNextFileW(Search,&Entry));
    return ::GetLastError()==ERROR_NO_MORE_FILES ? Result::Ok : Result::IO;
}
inline int64 JournalSize(const Reservation& Owner)
{
    LARGE_INTEGER Size{};
    return ::GetFileSizeEx(Owner.File,&Size) ? Size.QuadPart : -1;
}
}

// A stage stays open through its no-replace rename. The same handle owns
// rollback, verification and cleanup. Never unlink a name supplied by a rival.
struct FStage
{
    HANDLE File=INVALID_HANDLE_VALUE;
    FString Target;
    bool Named=false;
    FStage()=default;
    FStage(const FStage&)=delete;
    bool Open() const { return File!=INVALID_HANDLE_VALUE; }
    void Adopt(Storage::Reservation& Owner)
    {
        File=Owner.Source.Take();
    }
    Storage::Result Acquire(const FString& Name,const Storage::FileId* Expected)
    {
        File=::CreateFileW(*Name,GENERIC_READ|Storage::DeleteAccess|(Expected ? 0 : GENERIC_WRITE),
            FILE_SHARE_READ,nullptr,Expected ? OPEN_EXISTING : CREATE_NEW,FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
        if (!Open()) return Storage::FileError();
        return Expected ? Expected->Check(File) : Storage::Result::Ok;
    }
    Storage::Result Identify(Storage::FileId& Id) const { return Id.Load(File,false); }
    bool Reopen(const FString& Name,int64 Expected) const
    {
        Storage::Handle Reader(::CreateFileW(*Name,GENERIC_READ,Storage::ShareAll,nullptr,OPEN_EXISTING,
            FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
        Storage::FileId Id;
        return Matches(Expected) && Id.Load(File,false)==Storage::Result::Ok &&
            Id.Check(Reader.Value)==Storage::Result::Ok;
    }
    int64 Length() const
    {
        LARGE_INTEGER Size{};
        return ::GetFileSizeEx(File,&Size) ? Size.QuadPart : -1;
    }
    bool Read(int64 Offset,void* Buffer,int32 Count) const
    {
        return Storage::ReadAt(File,Offset,Buffer,Count)==Storage::Result::Ok;
    }
    Storage::Result Move(const FString& Destination,int64 Size)
    {
        Target=Destination;
        Named=false;
        return Publish(Size);
    }
    explicit FStage(const FString& Path)
    {
        Target=FPaths::ConvertRelativePathToFull(Path);
        FPaths::MakePlatformFilename(Target);
        File=::CreateFileW(*(Target+TEXT(".part")),GENERIC_READ|GENERIC_WRITE|Storage::DeleteAccess,
            FILE_SHARE_READ,nullptr,CREATE_NEW,FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
    }
    bool Attach(Storage::Reservation& Space,bool Manifest) const
    {
        if (File==INVALID_HANDLE_VALUE) return false;
        (Manifest ? Space.Manifest : Space.Data)=File;
        return true;
    }
    ~FStage(){ Close(); }
    void Close()
    {
        if (File!=INVALID_HANDLE_VALUE) ::CloseHandle(File);
        File=INVALID_HANDLE_VALUE;
    }
    bool Write(const uint8* Data,int32 Size) { return Storage::Write(File,Data,Size); }
    bool Flush() { return ::FlushFileBuffers(File)!=0; }
    bool Truncate(const Storage::Path& Root,int64 End)
    {
        Storage::Guard Lock(Root);
        return Lock.Locked && Storage::At(File,End) && ::SetEndOfFile(File)!=0;
    }
    bool Matches(int64 Expected) const
    {
        LARGE_INTEGER Size{};
        BY_HANDLE_FILE_INFORMATION Info{};
        return ::GetFileInformationByHandle(File,&Info) && Info.nNumberOfLinks==1 &&
            !(Info.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT) &&
            ::GetFileSizeEx(File,&Size) && Size.QuadPart==Expected;
    }
    Storage::Result Publish(int64 Expected)
    {
        if (!Matches(Expected)) return Storage::Result::Identity;
        if (Named) return Storage::Result::Ok;
        const int32 Bytes=Target.Len()*sizeof(TCHAR);
        TArray<uint8> Buffer;
        Buffer.SetNumZeroed(sizeof(FILE_RENAME_INFO)+Bytes);
        auto* Rename=reinterpret_cast<FILE_RENAME_INFO*>(Buffer.GetData());
        Rename->FileNameLength=Bytes; // ReplaceIfExists stays false.
        FMemory::Memcpy(Rename->FileName,*Target,Bytes);
        if (!::SetFileInformationByHandle(File,FileRenameInfo,Rename,Buffer.Num())) return Storage::FileError();
        Named=true;
        return Storage::Result::Ok;
    }
    Storage::Result Discard()
    {
        if (File==INVALID_HANDLE_VALUE) return Storage::Result::Ok;
        FILE_DISPOSITION_INFO Info{1};
        if (!::SetFileInformationByHandle(File,FileDispositionInfo,&Info,sizeof(Info))) return Storage::FileError();
        Close();
        return Storage::Result::Ok;
    }
    bool Verify(int64 Size,const FString& Crc)
    {
        if (!Named || !Matches(Size) || !Storage::At(File,0)) return false;
        uint8 Buffer[16384];
        uint32 Sum=0;
        while (Size>0)
        {
            const DWORD Want=DWORD(FMath::Min<int64>(Size,sizeof(Buffer)));
            DWORD Read=0;
            if (!::ReadFile(File,Buffer,Want,&Read,nullptr) || Read!=Want) return false;
            Sum=FCrc::MemCrc32(Buffer,Read,Sum);
            Size-=Read;
        }
        return FString::Printf(TEXT("%08x"),Sum)==Crc;
    }
};
}
