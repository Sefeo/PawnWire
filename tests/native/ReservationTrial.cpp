// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#define NOMINMAX
#include <windows.h>
#include <iostream>
#include <memory>
// Simulate a volume without extended disposition and a refusal on the
// leased handle. Forward everything else to the actual file system.
static DWORD DispositionError=0;
static BOOL TrialDisposition(HANDLE File,FILE_INFO_BY_HANDLE_CLASS Which,LPVOID Buffer,DWORD Size)
{
    if (Which==FileDispositionInfoEx && DispositionError)
    {
        SetLastError(DispositionError);
        return FALSE;
    }
    return SetFileInformationByHandle(File,Which,Buffer,Size);
}
#define SetFileInformationByHandle TrialDisposition
#include "WireReservation.h"
#undef SetFileInformationByHandle
using namespace PawnWire::Storage;

int wmain(int argc,wchar_t** argv)
{
    if (argc!=2) return 2;
    Reservation R;
    R.Root=argv[1];
    R.Folder=R.Root+L"\\"+std::to_wstring(GetCurrentProcessId());
    if (!CreateDirectoryW(R.Folder.c_str(),nullptr)) return 3;
    R.Header.Kind=1;
    const DWORD Id=GetCurrentProcessId();
    memcpy(R.Header.Generation,&Id,sizeof(Id));
    Reservation Claim;
    Claim.Root=R.Root;
    Claim.Folder=R.Root+L"\\dead";
    const Path Name=Claim.Folder+L"\\journal.bin";
    Handle Reader(INVALID_HANDLE_VALUE);
    Candidate Expected;
    std::cout<<"ready"<<std::endl;
    bool History=false;
    std::unique_ptr<Guard> Holder;
    std::string Op;
    while (std::cin>>Op)
    {
        if (Op=="history") { R.Header.Kind=3; std::cout<<"0"<<std::endl; }
        else if (Op=="reserve")
        {
            Bytes Need,Limit;
            std::cin>>Need>>Limit;
            std::cout<<int(R.Grow(Need,Limit))<<std::endl;
        }
        else if (Op=="lower")
        {
            Bytes Ceiling;
            std::cin>>Ceiling;
            std::cout<<int(R.Lower(Ceiling))<<std::endl;
        }
        else if (Op=="fill")
        {
            // Give the journal its real length, as its first frame and tables do.
            Bytes Length,End=0;
            std::cin>>Length;
            const std::string Zero(size_t(Length-sizeof(Prefix)),'\0');
            std::cout<<(R.Append(sizeof(Prefix),Zero.data(),DWORD(Zero.size()),End) ? End : -1)<<std::endl;
        }
        else if (Op=="safety")
        {
            Guard Lock(R.Root);
            Totals Sum;
            if (!Lock.Locked || Scan(R.Root,R.Folder,Sum)!=Result::Ok) return 14;
            std::cout<<Sum.Safety<<std::endl;
        }
        else if (Op=="guard")
        {
            Holder=std::make_unique<Guard>(R.Root);
            std::cout<<(Holder->Locked ? "guarded" : "busy")<<std::endl;
        }
        else if (Op=="unguard") { Holder.reset(); std::cout<<"free"<<std::endl; }
        else if (Op=="reader" || Op=="deny")
        {
            Reader.Value=CreateFileW(Name.c_str(),GENERIC_READ,Op=="reader" ? ShareAll : FILE_SHARE_READ|FILE_SHARE_WRITE,
                nullptr,OPEN_EXISTING,FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
            if (Reader.Value==INVALID_HANDLE_VALUE) return 9;
            std::cout<<"held"<<std::endl;
        }
        else if (Op=="inspect")
            std::cout<<int(Expected.Inspect(Claim.Folder,Blocks::Part))<<std::endl;
        else if (Op=="claim" || Op=="foreign")
        {
            unsigned char Generation[16]={42};
            auto Status=Claim.Claim(Expected,Generation,[&](const Prefix&,auto Read){
                char Tail[4];
                auto Check=Read(sizeof(Prefix),Tail,sizeof(Tail));
                if (Check!=Result::Ok) return Check;
                return Op=="claim" && !memcmp(Tail,"tail",4) ? Result::Ok : Result::Identity;
            });
            if (Status==Result::Ok && (!Claim.Data || Claim.Granted!=56 || Claim.Header.Generation[0]!=42)) return 10;
            if (Status!=Result::Ok && Claim.Open()) return 11;
            std::cout<<int(Status)<<std::endl;
        }
        else if (Op=="release")
        {
            Claim.Release();
            if (Claim.Data || Claim.Granted || Claim.Grow(56,200)!=Result::Conflict) return 12;
            std::cout<<"released"<<std::endl;
        }
        else if (Op=="grow")
            std::cout<<int(Claim.Grow(200,200))<<std::endl;
        else if (Op=="live")
        {
            Bytes Ceiling=0;
            std::cout<<(ReadLive(Name,Ceiling,History) ? Ceiling : -1)<<std::endl;
        }
        else if (Op=="unsupported" || Op=="permission")
        {
            DispositionError=Op=="unsupported" ? ERROR_NOT_SUPPORTED : ERROR_ACCESS_DENIED;
            const auto Status=Claim.Retire();
            DispositionError=0;
            std::cout<<int(Status)<<std::endl;
        }
        else if (Op=="retire")
        {
            if (Claim.Open())
            {
                char Tail[4];
                if (Claim.Read(56,Tail,4)!=Result::Ok || memcmp(Tail,"tail",4)) return 13;
            }
            std::cout<<int(Claim.Retire())<<std::endl;
        }
        else if (Op=="torn")
        {
            Guard Lock(R.Root);
            if (!Lock.Locked || !At(R.File,52) || !Write(R.File,"torn",4)) return 4;
            R.Invalid=true;
            std::cout<<"torn"<<std::endl;
        }
        else if (Op=="probe")
        {
            DWORD Owner;
            std::cin>>Owner;
            Guard Lock(R.Root);
            Bytes Ceiling=0;
            if (!Lock.Locked || !ReadLive(R.Root+L"\\"+std::to_wstring(Owner)+L"\\journal.bin",Ceiling,History)) return 7;
            std::cout<<Ceiling<<std::endl;
            std::cin>>Op;
            Totals Sum;
            if (Op!="scan" || Scan(R.Root,R.Folder,Sum)!=Result::Ok) return 8;
            std::cout<<Sum.Actual<<std::endl;
        }
        else if (Op=="exit") return 0; // Deliberately let the OS release the owner.
        else return 5;
    }
    return 6;
}
