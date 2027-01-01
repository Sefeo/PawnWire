// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included only in disposable test hosts.
static bool Sweep(FBytes& Journal,FBytes& Blocks,const FString& Id);
// Change semantic facts while retaining a correct envelope and checksum.
static bool Contradictions(const FBytes& Journal,FBytes& Blocks,const FString& Id)
{
    int32 At=sizeof(Storage::Prefix);
    FEnvelope H;
    for (int32 I=0; I<=2; ++I)
    {
        FMemory::Memcpy(&H,Journal.GetData()+At,sizeof(H));
        if (I<2) At+=sizeof(H)+H.Length;
    }
    for (int32 I=0; I<3; ++I)
    {
        FData Seal;
        if (!Decode(FBytes(Journal.GetData()+At+sizeof(H),H.Length),Seal)) return false;
        const auto Window=Seal->GetObjectField(TEXT("facts"))->GetObjectField(TEXT("loss_windows"))->GetObjectField(TEXT("motion"));
        if (I==0) Window->SetNumberField(TEXT("first"),.1);
        if (I==1) Window->RemoveField(TEXT("at_most"));
        if (I==2) Seal->SetBoolField(TEXT("pawns"),true);
        FString Text;
        auto Writer=TJsonWriterFactory<TCHAR,TCondensedJsonPrintPolicy<TCHAR>>::Create(&Text);
        if (!FJsonSerializer::Serialize(Seal.ToSharedRef(),Writer)) return false;
        FTCHARToUTF8 Body(*Text);
        FEnvelope Changed=H;
        Changed.Length=Body.Length();
        const auto* Raw=reinterpret_cast<const uint8*>(Body.Get());
        Changed.Crc=Check(Changed,Raw);
        FBytes J(Journal.GetData(),At);
        J.Append(reinterpret_cast<const uint8*>(&Changed),sizeof(Changed));
        J.Append(Raw,Body.Length());
        FMemoryReader S(J),D(Blocks);
        const auto R=Replay(S,D,Id,ProjectIdentity());
        if (R.Seals!=1 || R.Result!=(I==2 ? EResult::Damaged : EResult::BadJournal)) return false;
    }
    UE_LOG(LogTemp,Display,TEXT("PW_JOURNAL SEMANTICS"));
    return true;
}

void Compare(const FClip& C,const FData& Manifest)
{
    const auto& Lease=*C.JournalLease;
    FBytes Journal,Blocks,PublishedBytes;
    Journal.SetNumUninitialized(int32(Lease.Bytes));
    FData M;
    // The publisher still owns write and delete access on both stages.
    auto ReadPinned=[&](const TCHAR* Name,FBytes& Out){
        FString Path=Native(C.Root/Name);
        Storage::Handle File(::CreateFileW(*Path,GENERIC_READ,Storage::ShareAll,nullptr,OPEN_EXISTING,
            FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
        LARGE_INTEGER Size{};
        if (!::GetFileSizeEx(File.Value,&Size) || Size.QuadPart<0 || Size.QuadPart>64*1024*1024) return false;
        Out.SetNumUninitialized(int32(Size.QuadPart));
        DWORD Got=0;
        return ::ReadFile(File.Value,Out.GetData(),Out.Num(),&Got,nullptr) && Got==uint32(Out.Num());
    };
    if (Lease.Space->Read(0,Journal.GetData(),Journal.Num())!=Storage::Result::Ok ||
        (C.DataBytes && !ReadPinned(TEXT("blocks.bin"),Blocks)) ||
        (!C.DataBytes && IFileManager::Get().FileExists(*(C.Root/TEXT("blocks.bin")))) ||
        !ReadPinned(TEXT("manifest.json"),PublishedBytes) || !Decode(PublishedBytes,M))
    {
        UE_LOG(LogTemp,Error,TEXT("PW_JOURNAL unreadable %s"),*C.Id);
        return;
    }
    FMemoryReader Stream(Journal),Data(Blocks);
    const FString Project=ProjectIdentity();
    const double Began=FPlatformTime::Seconds();
    auto R=Replay(Stream,Data,C.Id,Project);
    const double ReplayMs=(FPlatformTime::Seconds()-Began)*1000.;
    if (R.State)
        UE_LOG(LogTemp,Display,TEXT("PW_REPLAY id=%s duration_s=%.6f seals=%d records=%d bytes=%lld elapsed_ms=%.3f"),
            *C.Id,R.State->GetNumberField(TEXT("duration")),R.Seals,R.Index.Num(),R.Bytes,ReplayMs);
    const auto& Index=M->GetArrayField(TEXT("blocks"));
    bool Good=R.State && R.Index.Num()==Index.Num();
    if (!C.DataBytes) Good=Good && R.Result==EResult::Prefix && !R.Playable() && R.Seals>0;
    else Good=Good && R.Final && R.Final->GetNumberField(TEXT("length"))==PublishedBytes.Num() &&
        Field(R.Final,TEXT("crc"))==FString::Printf(TEXT("%08x"),FCrc::MemCrc32(PublishedBytes.GetData(),PublishedBytes.Num())) &&
        Field(R.Final,TEXT("reason"))==Field(Manifest,TEXT("ended_early"));
    if (Good)
    {
        for (int32 I=0; I<R.Index.Num(); ++I)
            if (R.Index[I].Json!=C.Index[I].Json) { Good=false; UE_LOG(LogTemp,Error,TEXT("PW_JOURNAL index %d"),I); break; }
        for (auto Source:{R.Header,R.State})
            for (const auto& Pair:Source->Values)
            {
                if (Source==R.Header && Pair.Key==TEXT("capture_policy")) continue;
                if (Pair.Key==TEXT("identity") || Pair.Key==TEXT("captured_utc") || Pair.Key==TEXT("keys") || Pair.Key==TEXT("start") ||
                    (Source==R.Header && Pair.Key==TEXT("save"))) continue;
                if (Pair.Key==TEXT("duration") && M->GetNumberField(Pair.Key)>=Pair.Value->AsNumber()) continue;
                if (Pair.Key==TEXT("loss_windows") && M->HasField(TEXT("ended_early")) &&
                    !Pair.Value->AsObject()->HasField(TEXT("markers"))) M->GetObjectField(Pair.Key)->RemoveField(TEXT("markers"));
                const auto Other=M->TryGetField(Pair.Key);
                if (!Other || !FJsonValue::CompareEqual(*Pair.Value,*Other))
                {
                    UE_LOG(LogTemp,Error,TEXT("PW_JOURNAL field %s"),*Pair.Key);
                    Good=false;
                }
            }
        // A published save proves its own press, and its checkpoints end where its tail did.
        if (R.Save)
        {
            const int64 Pressed=int64(R.Save->GetNumberField(TEXT("pressed"))),Marker=int64(R.Save->GetNumberField(TEXT("marker")));
            const bool Anchor=!C.DataBytes || (R.Press==(Marker ? EPress::Verified : EPress::PostPlay) && (!Marker ||
                FMath::Abs(R.Ends.Last()-Pressed-Micros(M->GetNumberField(TEXT("tail_actual"))))<=1));
            if (!Anchor || Pressed!=Micros(M->GetNumberField(TEXT("save"))) || Marker!=int64(M->GetNumberField(TEXT("marker_seq"))) ||
                R.Save->GetNumberField(TEXT("tail"))!=M->GetNumberField(TEXT("tail_requested")))
            {
                UE_LOG(LogTemp,Error,TEXT("PW_JOURNAL anchor press=%d end=%lld pressed=%lld"),int32(R.Press),
                    R.Ends.Num() ? R.Ends.Last() : -1,Pressed);
                Good=false;
            }
        }
        if (C.Map==TEXT("JournalOwnership")) Good&=Contradictions(Journal,Blocks,C.Id);
        if (C.Map==TEXT("JournalSweep")) Good&=Sweep(Journal,Blocks,C.Id);
    }
    const FString Info=FString::Printf(TEXT("%s %s %s result=%d seals=%d/%u records=%d/%d bytes=%lld/%d read=%lld/%lld press=%d"),
        *C.Id,*C.Mode,*C.Detail,int32(R.Result),R.Seals,Lease.Sequence-(R.Final ? 2 : 1),R.Index.Num(),Index.Num(),R.Bytes,Blocks.Num(),Stream.Tell(),Data.Tell(),int32(R.Press));
    if (Good) { UE_LOG(LogTemp,Display,TEXT("PW_JOURNAL OK %s"),*Info); }
    else UE_LOG(LogTemp,Error,TEXT("PW_JOURNAL FAIL %s"),*Info);
}

static bool Sweep(FBytes& Journal,FBytes& Blocks,const FString& Id)
{
    const FString Project=ProjectIdentity();
    auto Run=[&](FBytes& J,FBytes& B){
        FMemoryReader S(J),D(B);
        return Replay(S,D,Id,Project);
    };
    TArray<int32> Frames,Tracks;
    for (int32 At=sizeof(Storage::Prefix); At<Journal.Num();)
    {
        Frames.Add(At);
        FEnvelope H;
        FMemory::Memcpy(&H,Journal.GetData()+At,sizeof(H));
        At+=sizeof(H)+H.Length;
    }
    for (int32 At=0; At<Blocks.Num();)
    {
        Tracks.Add(At);
        int32 N;
        FMemory::Memcpy(&N,Blocks.GetData()+At+4,4);
        At+=52+N;
    }
    if (Frames.Num()!=5 || Tracks.Num()!=5) return false;
    FBytes Torn=Journal;
    Torn[sizeof(Storage::Prefix)-1]^=1;
    if (!Run(Torn,Blocks).Final) return false;
    const int32 Middle=Tracks[2];
    FMemoryReader Foreign(Journal),Original(Blocks);
    if (Replay(Foreign,Original,Id,Project+TEXT("other")).Result!=EResult::Foreign) return false;
    auto Control=Run(Journal,Blocks);
    if (!Control.Playable() || Control.Ends.Num()!=3 || Control.Ends[0]!=Control.Ends[2]) return false;
    for (int32 Trial=0; Trial<4; ++Trial)
    {
        FGroup G;
        G.From=500000;
        G.To=1000000;
        FClip Scratch;
        auto Row=MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("event"),TEXT("warning"));
        Row->SetStringField(TEXT("source"),TEXT("process_log"));
        Row->SetNumberField(TEXT("tick"),1);
        Row->SetNumberField(TEXT("t"),Trial==0 ? -0.01 : Trial==1 ? 1.000001 : .25);
        if (Trial==2) Row->SetNumberField(TEXT("last"),1.1);
        if (InspectRow(Row,TEXT("diagnostics"),1,G,Scratch)!=(Trial==3)) return false;
    }
    for (int32 I=0; I<Frames.Num(); ++I)
    {
        const int32 End=Frames.IsValidIndex(I+1) ? Frames[I+1] : Journal.Num();
        for (int32 Cut:{Frames[I],Frames[I]+1,Frames[I]+35,Frames[I]+36,End-1})
        {
            FBytes J(Journal.GetData(),Cut);
            const auto R=Run(J,Blocks);
            if (R.Seals!=FMath::Max(0,I-1) || R.Final || (Cut!=Frames[I] && R.Result!=EResult::Torn)) return false;
        }
    }
    for (int32 At:Tracks)
    {
        for (int32 Offset:{0,1,51,52})
        {
            FBytes B(Blocks.GetData(),At+Offset);
            auto R=Run(Journal,B);
            if (R.Result!=EResult::Damaged || R.Bytes!=(At<Middle ? 0 : Middle)) return false;
        }
        for (int32 Offset:{4,8,16,32,48,52})
        {
            FBytes B=Blocks;
            B[At+Offset]^=1;
            auto R=Run(Journal,B);
            if (R.Result!=EResult::Damaged || R.Bytes!=(At<Middle ? 0 : Middle) ||
                R.Index.Num()!=(At<Middle ? 0 : 2)) return false;
        }
    }
    FBytes J=Journal;
    J[Frames[2]+36]^=1;
    if (Run(J,Blocks).Result!=EResult::BadJournal) return false;
    J=Journal;
    J.Add(0);
    if (Run(J,Blocks).Final) return false;
    FBytes B=Blocks;
    B.Add(1);
    if (Run(Journal,B).Final) return false;
    J.SetNum(Frames[4]);
    if (Run(J,B).Result!=EResult::Uncommitted || Run(J,Blocks).Result!=EResult::Prefix) return false;
    for (int32 Trial=0; Trial<4; ++Trial)
    {
        J=Journal;
        auto* At=J.GetData()+Frames[2];
        FEnvelope H;
        FMemory::Memcpy(&H,At,sizeof(H));
        if (Trial==0) H.Generation=FGuid::NewGuid();
        if (Trial==1) H.Sequence++;
        if (Trial==2) H.Version++;
        H.Crc=Check(H,At+sizeof(H));
        if (Trial==3) H.Length=MAX_uint32;
        FMemory::Memcpy(At,&H,sizeof(H));
        auto R=Run(J,Blocks);
        if (R.Bytes!=Middle || R.Result!=(Trial==0 ? EResult::Foreign : Trial==2 ?
            EResult::Unsupported : EResult::BadJournal)) return false;
    }
    FData Parsed;
    const ANSICHAR Duplicate[]="{\"n\":1,\"n\":2}";
    if (Decode(FBytes(reinterpret_cast<const uint8*>(Duplicate),sizeof(Duplicate)-1),Parsed)) return false;
    int32 Size;
    FMemory::Memcpy(&Size,Blocks.GetData()+8,4);
    FString Damage;
    FBytes Packed(Blocks.GetData()+52,Tracks[1]-52);
    Packed.Add(0);
    if (Inflate(Packed,Size,Parsed,Damage)) return false;
    Packed.SetNum(Packed.Num()-2);
    if (Inflate(Packed,Size,Parsed,Damage)) return false;
    UE_LOG(LogTemp,Display,TEXT("PW_JOURNAL SWEEP prefix=%d"),Middle);
    return true;
}

// Use the actual pipe and the same publication continuation as Update.
// Advance only the retry clock. No sleeps, polling or extra editor starts.
static bool Rewrite(const FBytes& In,int32 Frame,TFunctionRef<void(FJsonObject&)> Change,FBytes& Out);

static bool PublicationTrials()
{
    FClipWriter W;
    auto Queue=[&](int32 Fault){
        auto C=MakeShared<FClip>();
        C->Metadata.Pool=W.Budget;
        C->Id=FGuid::NewGuid().ToString(EGuidFormats::Digits).Left(16).ToLower();
        C->Root=FClipWriter::Directory()/C->Id;
        C->Project=FApp::GetProjectName();
        C->Map=TEXT("Publication");
        C->World=TEXT("game");
        C->CapturedUtc=FDateTime::UtcNow().ToIso8601();
        C->Mode=TEXT("Manual");
        C->Detail=TEXT("Full");
        C->Start=10;
        W.TrialWriteFault(Fault,1);
        for (int32 I=0; I<2; ++I)
        {
            auto B=MakeShared<FChunk>();
            B->Start=10+I;
            B->End=B->Start+1;
            auto& E=B->Rows.AddDefaulted_GetRef();
            E.Time=E.Last=B->End;
            E.Seq=I+1;
            E.Track=TEXT("markers"); E.Kind=TEXT("bookmark"); E.Source=TEXT("test");
            W.Write(C,B,B->End);
        }
        W.TrialDrain();
        return C;
    };
    for (int32 Fault:{0,5,6,7,8,9,10,11,12,13,14,16,17,20})
    {
        auto C=Queue(Fault);
        const FString Target=C->Root/(Fault==12 ? TEXT("blocks.bin") : TEXT("manifest.json"));
        if ((Fault==12 || Fault==13) && !FFileHelper::SaveStringToFile(TEXT("rival"),*Target)) return false;
        FString Notice;
        if (Fault==5 && (!W.Notice(Notice) || !C->JournalLease->Failed)) return false;
        W.Finish(C,12,0,0,0);
        W.TrialDrain();
        FReceipt Result;
        if (Fault==17)
        {
            if (!W.CanRetry() || !W.Receive(Result) || !Result.Error.IsEmpty()) return false;
            auto Recorder=MakeUnique<FRecorder>();
            Recorder->Library.Add(Result);
            if (Recorder->Share(C->Id,true,TEXT(""),TEXT(""))) return false;
            W.TrialTick(FPlatformTime::Seconds()+1,true);
            if (W.Receive(Result) || W.CanRetry() || !Recorder->Share(C->Id,true,TEXT(""),TEXT(""))) return false;
            W.Remove({C->Id});
            UE_LOG(LogTemp,Display,TEXT("PW_STORAGE case=17 private until cleanup"));
            continue;
        }
        if (Fault==6 || Fault==9 || Fault==14 || Fault==16 || Fault==20)
        {
            if (W.Receive(Result)) return false;
            auto Other=Queue(0);
            W.Finish(Other,12,0,0,0);
            W.TrialDrain();
            if (!W.Receive(Result) || Result.Id!=Other->Id || !Result.Error.IsEmpty()) return false;
            W.Remove({Other->Id});
            W.TrialDrain();
            const double Future=FPlatformTime::Seconds()+4;
            W.TrialTick(Fault==6 || Fault==14 ? Future-3.5 : Future);
            // The last attempt at close publishes 16, whose lock is gone, and gives up on 20.
            if (Fault==9 || Fault==16 || Fault==20)
            {
                if (!W.CanRetry() || W.Receive(Result)) return false;
                if (Fault==9) W.TrialTick(Future+1,true);
                else W.Shutdown();
            }
        }
        if (!W.Receive(Result) || Result.Id!=C->Id || W.Receive(Result)) return false;
        const bool Success=Fault==0 || Fault==5 || Fault==6 || Fault==9 || Fault==14 || Fault==16;
        if (Result.Error.IsEmpty()!=Success || Result.bPrivatePrefix==Success) return false;
        if (Success) W.Remove({C->Id});
        else
        {
            if (Fault==7 && Result.Error!=TEXT("permission_denied")) return false;
            if (Fault==12 || Fault==13)
            {
                FString Text;
                if (!FFileHelper::LoadFileToString(Text,*Target) || Text!=TEXT("rival")) return false;
            }
            FBytes Journal,Blocks;
            if (!FFileHelper::LoadFileToArray(Journal,*(C->Root/TEXT("journal.bin"))) ||
                !FFileHelper::LoadFileToArray(Blocks,*(C->Root/((Fault==7 || Fault==11 || Fault==12) ?
                    TEXT("blocks.bin.part") : TEXT("blocks.bin"))))) return false;
            FMemoryReader Stream(Journal),Data(Blocks);
            const auto R=Replay(Stream,Data,C->Id,ProjectIdentity());
            if (!R.Playable() || R.Seals!=(Fault==11 ? 1 : 2)) return false;
            if (Fault==10)
            {
                // A recording's header may not claim to be a save.
                FBytes Claimed;
                if (!Rewrite(Journal,0,[](FJsonObject& F){ F.SetObjectField(TEXT("save"),MakeShared<FJsonObject>()); },
                    Claimed)) return false;
                FMemoryReader Bad(Claimed),Again(Blocks);
                if (Replay(Bad,Again,C->Id,ProjectIdentity()).Result!=EResult::BadJournal) return false;
            }
        }
        UE_LOG(LogTemp,Display,TEXT("PW_STORAGE case=%d result=%s"),Fault,*Result.Error);
    }
    W.Shutdown();
    return true;
}

// One block of a save trial. Every row is a marker.
struct FSaveRow { double Time; const TCHAR* Kind; int64 Seq; };
static TSharedPtr<FChunk> SaveBlock(double From,double To,std::initializer_list<FSaveRow> Rows)
{
    auto B=MakeShared<FChunk>();
    B->Start=From;
    B->End=To;
    B->Possession=1;
    for (const auto& Row:Rows)
    {
        auto& E=B->Rows.AddDefaulted_GetRef();
        E.Time=E.Last=Row.Time;
        E.Seq=Row.Seq;
        E.Track=TEXT("markers"); E.Kind=Row.Kind; E.Source=TEXT("recorder");
    }
    return B;
}

static TSharedPtr<FClip> SaveClip(FClipWriter& W,double Press,double Tail,int64 Marker)
{
    auto C=MakeShared<FClip>();
    C->Metadata.Pool=W.Budget;
    C->Id=FGuid::NewGuid().ToString(EGuidFormats::Digits).Left(16).ToLower();
    C->Root=FClipWriter::Directory()/C->Id;
    C->Project=FApp::GetProjectName();
    C->Map=TEXT("SaveTrial");
    C->World=TEXT("game");
    C->CapturedUtc=FDateTime::UtcNow().ToIso8601();
    C->Mode=C->Detail=TEXT("Lite");
    C->RequestedSeconds=30;
    C->Start=10;
    C->Press=C->Mark=Press;
    C->Tail=Tail;
    C->MarkerSeq=Marker;
    C->bAfterPlay=!Marker;
    return C;
}

// Change one frame and put the rest of the journal back around it.
static bool Rewrite(const FBytes& In,int32 Frame,TFunctionRef<void(FJsonObject&)> Change,FBytes& Out)
{
    int32 At=sizeof(Storage::Prefix);
    for (int32 I=0; At<In.Num(); ++I)
    {
        FEnvelope H;
        FMemory::Memcpy(&H,In.GetData()+At,sizeof(H));
        const int32 Next=At+sizeof(H)+H.Length;
        if (I==Frame)
        {
            FData Body;
            if (!Decode(FBytes(In.GetData()+At+sizeof(H),H.Length),Body)) return false;
            Change(*Body);
            FString Text;
            auto Writer=TJsonWriterFactory<TCHAR,TCondensedJsonPrintPolicy<TCHAR>>::Create(&Text);
            if (!FJsonSerializer::Serialize(Body.ToSharedRef(),Writer)) return false;
            FTCHARToUTF8 Utf8(*Text);
            H.Length=Utf8.Length();
            const auto* Raw=reinterpret_cast<const uint8*>(Utf8.Get());
            H.Crc=Check(H,Raw);
            Out=FBytes(In.GetData(),At);
            Out.Append(reinterpret_cast<const uint8*>(&H),sizeof(H));
            Out.Append(Raw,H.Length);
            Out.Append(In.GetData()+Next,In.Num()-Next);
            return true;
        }
        At=Next;
    }
    return false;
}

// Reopen disposable copies, never a live writer. Each attempt reconstructs its
// inventory from disk, including attempts interrupted during a previous repair.
static bool ReopenTrial(const FClip& C,const FBytes& Journal,const FBytes& Blocks,
    const FString& Case,const FBytes* Original=nullptr,bool Export=false)
{
    using namespace Recovery;
    using Storage::Result;
    FRequest Q;
    Q.Id=C.Id;
    Q.Root=FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA"))/TEXT("Reopen")/Case/TEXT("PawnWire/Clips");
    Q.Project=ProjectIdentity();
    Q.Generation=C.JournalLease->Generation;
    // A manifest staged before its final frame was written proves nothing: recovered from the journal, or discarded.
    const bool Staged=Case.StartsWith(TEXT("staged_"));
    Q.Action=Original && !Staged ? EAction::Finish : EAction::Recover;
    const FString Dir=Q.Root/Q.Id;
    const FString J=Dir/TEXT("journal.bin"),B=Dir/TEXT("blocks.bin"),P=B+TEXT(".part"),M=Dir/TEXT("manifest.json");
    auto& Files=IFileManager::Get();
    if (Files.DirectoryExists(*Dir) || !Files.MakeDirectory(*Dir,true) || !FFileHelper::SaveArrayToFile(Journal,*J) ||
        (!Blocks.IsEmpty() && !FFileHelper::SaveArrayToFile(Blocks,*(Case==TEXT("rename") ? P : B))) ||
        (Original && !FFileHelper::SaveArrayToFile(*Original,*(M+TEXT(".part"))))) return false;
    std::atomic<bool> Cancel{false};
    auto Run=[&](const FString& Point){
        Q.Stop=Point;
        const auto Status=Snapshot(Q);
        if (Status!=Result::Ok) return Status;
        const auto Outcome=Recovery::Apply(Q,Cancel);
        UE_LOG(LogTemp,Display,TEXT("PW_REOPEN %s %s status=%d state=%d"),*Case,*Point,int32(Outcome.Status),int32(Outcome.State));
        return Outcome.Status;
    };
    auto Same=[](const FString& Path,const FBytes& Expected){
        FBytes Read;
        return FFileHelper::LoadFileToArray(Read,*Path) && Read==Expected;
    };
    if (Case==TEXT("existing") || Case==TEXT("dual"))
    {
        if (!Files.Move(*M,*(M+TEXT(".part")),false)) return false;
        if (Case==TEXT("existing"))
            return Run({})==Result::Ok && Same(M,*Original) && Same(B,Blocks) && !Files.FileExists(*J);
        FBytes Longer=Blocks;
        Longer.Add(17);
        return FFileHelper::SaveArrayToFile(Longer,*P) && Run({})==Result::Conflict && Same(P,Longer) &&
            Same(M,*Original) && Same(B,Blocks) && Files.FileExists(*J);
    }
    if (Case==TEXT("late") || Case==TEXT("retire"))
    {
        const bool Before=Case==TEXT("late");
        const FString Grant=Dir/TEXT("shared.json");
        Q.BeforeCheck=[&](const TCHAR* Phase){
            if (FCString::Strcmp(Phase,Before ? TEXT("move") : TEXT("retire"))==0)
                FFileHelper::SaveStringToFile(TEXT("{}"),*Grant);
        };
        return Run({})==Result::Conflict && Files.FileExists(*Grant) && Files.FileExists(*J) &&
            Files.FileExists(*M)!=Before && Same(B,Blocks);
    }
    if (Case==TEXT("stale"))
    {
        if (Snapshot(Q)!=Result::Ok) return false;
        if (!Files.Move(*(B+TEXT(".old")),*B,false) || !FFileHelper::SaveArrayToFile(Blocks,*B)) return false;
        Q.Action=EAction::Discard;
        return Recovery::Apply(Q,Cancel).Status==Result::Identity && Same(B,Blocks) && Files.FileExists(*J);
    }
    if (Case==TEXT("tampered"))
    {
        if (Run(TEXT("json"))!=Result::Busy || !Same(P,Blocks)) return false;
        TArray<FString> Found;
        Files.FindFiles(Found,*(Dir/TEXT("recover-*.json")),true,false);
        if (Found.Num()!=1 || !FFileHelper::SaveArrayToFile(Blocks,*(Dir/Found[0]))) return false;
        return Run({})==Result::Conflict && Same(P,Blocks) && Same(Dir/Found[0],Blocks) && !Files.FileExists(*M);
    }
    if (Staged)
    {
        const FString Kind=Case.RightChop(7), Stage=M+TEXT(".part");
        const bool Nothing=Kind==TEXT("unknown") || Kind==TEXT("uncommitted");
        Q.Action=EAction::Inspect;
        if (Snapshot(Q)!=Result::Ok) return false;
        const auto Seen=Recovery::Apply(Q,Cancel);
        UE_LOG(LogTemp,Display,TEXT("PW_REOPEN %s inspect status=%d state=%d"),*Case,int32(Seen.Status),int32(Seen.State));
        if (Seen.Status!=Result::Ok || Seen.State!=(Nothing ? EState::Unproven : EState::Recoverable) ||
            !Same(B,Blocks) || !Same(Stage,*Original)) return false;
        Q.Action=EAction::Finish;
        if (Run({})!=Result::Conflict || !Same(Stage,*Original)) return false;
        Q.Action=EAction::Recover;
        if (Nothing && (Run({})!=Result::Conflict || !Same(Stage,*Original))) return false;
        if (Nothing || Kind==TEXT("discard"))
        {
            Q.Action=EAction::Discard;
            return Run({})==Result::Ok && !Files.FileExists(*J) && !Files.FileExists(*B) && !Files.FileExists(*Stage);
        }
        if (Kind==TEXT("space"))
        {
            Q.Free=0;
            return Run({})==Result::Space && Same(B,Blocks) && Same(Stage,*Original) && !Files.FileExists(*M);
        }
    }
    if (Case==TEXT("unknown") || Case==TEXT("uncommitted"))
    {
        // Ours, but its journal proves nothing of this data: never recovered, and discarded only while alone.
        if (Run({})!=Result::Conflict || !Same(B,Blocks)) return false;
        Q.Action=EAction::Inspect;
        if (Snapshot(Q)!=Result::Ok) return false;
        const auto Seen=Recovery::Apply(Q,Cancel);
        if (Seen.Status!=Result::Ok || Seen.State!=EState::Unproven || !Same(B,Blocks)) return false;
        Q.Action=EAction::Discard;
        const FString Beside=M;
        if (!FFileHelper::SaveArrayToFile(Blocks,*Beside) || Run({})!=Result::Identity || !Same(B,Blocks) ||
            !Same(Beside,Blocks) || !Files.FileExists(*J) || !Files.Delete(*Beside)) return false;
        return Run({})==Result::Ok && !Files.FileExists(*J) && !Files.FileExists(*B);
    }
    if (Case==TEXT("discard") || Case==TEXT("absent") || Case==TEXT("empty"))
    {
        if (Case==TEXT("empty"))
        {
            // Killed after the data file was created and before its first record.
            Q.Action=EAction::Inspect;
            if (!FFileHelper::SaveArrayToFile(FBytes(),*B) || Snapshot(Q)!=Result::Ok) return false;
            const auto Seen=Recovery::Apply(Q,Cancel);
            if (Seen.Status!=Result::Ok || Seen.State!=EState::DiscardOnly || !Files.FileExists(*B)) return false;
        }
        Q.Action=EAction::Discard;
        return Run({})==Result::Ok && !Files.FileExists(*J) && !Files.FileExists(*B) && Run({})!=Result::Ok;
    }
    if (Case==TEXT("space"))
    {
        Q.Free=0;
        return Run({})==Result::Space && Same(B,Blocks) && !Files.FileExists(*M);
    }
    if (Case==TEXT("invalid") || Case==TEXT("foreign") || Case==TEXT("mismatch") || Case==TEXT("grant"))
    {
        const FString Bad=Case==TEXT("invalid") ? M : Case==TEXT("mismatch") ? P :
            Case==TEXT("grant") ? Dir/TEXT("shared.json") : Dir/TEXT("recover-foreign.bin");
        FBytes Rival=Blocks;
        Rival[0]^=1;
        if (!FFileHelper::SaveArrayToFile(Rival,*Bad)) return false;
        return Run({})!=Result::Ok && Run({})!=Result::Ok && Same(B,Blocks) && Same(Bad,Rival);
    }
    if (Case==TEXT("badfinish"))
        return Run({})==Result::Conflict && Same(B,Blocks) && Same(M+TEXT(".part"),*Original);
    if (!Export)
    {
        const FString Point=Case==TEXT("rename") ? TEXT("blocks") : Staged ? Case.RightChop(7) : Original ? TEXT("ready") : Case;
        if (Run(Point)!=Result::Busy) return false;
        if (!Files.FileExists(*M) && !Same(B,Blocks) && !Same(P,Blocks)) return false;
        if (Staged && Files.FileExists(*(M+TEXT(".part")))) return false;
        if (Case==TEXT("ready")) Q.Free=0;
        if (Run(TEXT("published"))!=Result::Busy && !Files.FileExists(*M)) return false;
        if (Files.FileExists(*J) && Run({})!=Result::Ok) return false;
    }
    else if (Case==TEXT("manualprefix"))
    {
        FWorker Worker;
        FOutcome Outcome;
        if (Snapshot(Q)!=Result::Ok || !Worker.Start(Q) || Worker.Start(Q)) return false;
        const double End=FPlatformTime::Seconds()+3;
        while (!Worker.Poll(Outcome))
        {
            if (FPlatformTime::Seconds()>End) return false;
            FPlatformProcess::Sleep(.005f);
        }
        if (Outcome.Status!=Result::Ok || Outcome.State!=EState::Published) return false;
    }
    else if (Run({})!=Result::Ok) return false;
    FBytes Published;
    FData Info;
    if (!FFileHelper::LoadFileToArray(Published,*M) || !Decode(Published,Info) ||
        Info->GetNumberField(TEXT("schema"))!=(Original && !Staged ? 4 : 5) || (Original && !Staged && Published!=*Original) ||
        Files.FileExists(*J) || Files.FileExists(*P) || Run({})==Result::Ok || !Same(M,Published)) return false;
    TArray<FString> Entries;
    Files.FindFiles(Entries,*(Dir/TEXT("*")),true,true);
    return Entries.Num()==2 && Entries.Contains(TEXT("blocks.bin")) && Entries.Contains(TEXT("manifest.json"));
}

// A recording whose last facts are known. Both variants write the same log, and only the door differs. Replay must
// choose the same references from any whole prefix, and a refused checkpoint must add none.
static bool EvidenceTrial(bool Opens)
{
    FClipWriter W;
    auto C=SaveClip(W,0,0,0);
    C->Mode=TEXT("Manual");
    C->Detail=TEXT("Full");
    C->RequestedSeconds=0;
    C->bKeys=true;
    C->bAfterPlay=false;
    W.TrialWriteFault(10);
    int64 Seq=0;
    TSharedPtr<FChunk> B;
    auto Open=[&](double From,double To,int64 Possession=1){
        B=MakeShared<FChunk>();
        B->Start=From;
        B->End=To;
        B->Possession=Possession;
    };
    auto Put=[&](const TCHAR* Track,const TCHAR* Kind,double Time)->FObservation&{
        auto& E=B->Rows.AddDefaulted_GetRef();
        E.Seq=++Seq;
        E.Track=Track; E.Kind=Kind; E.Source=TEXT("test");
        E.Time=E.Last=Time;
        return E;
    };
    auto Door=[&](double Time,bool Locked,const TCHAR* World=TEXT("w")){
        auto& E=Put(TEXT("adapters"),TEXT("fact"),Time);
        auto Fields=MakeShared<FJsonObject>();
        Fields->SetBoolField(TEXT("locked"),Locked);
        E.Detail=MakeShared<FJsonObject>();
        E.Detail->SetStringField(TEXT("name"),TEXT("door"));
        E.Detail->SetStringField(TEXT("peer"),TEXT("standalone"));
        E.Detail->SetStringField(TEXT("world"),World);
        E.Detail->SetObjectField(TEXT("fields"),Fields);
        return E.Seq;
    };
    auto Gate=[&](const TCHAR* Kind,double Time,bool Open,int64 Related){
        auto& E=Put(TEXT("objects"),Kind,Time);
        E.Detail=MakeShared<FJsonObject>();
        E.Detail->SetStringField(TEXT("object"),TEXT("Gate"));
        E.Detail->SetNumberField(TEXT("lifetime"),7);
        E.Detail->SetBoolField(TEXT("bOpen"),Open);
        E.Detail->SetNumberField(TEXT("related"),Related);
        return E.Seq;
    };
    // More highlights than the timeline keeps, an exception among them, and a row of every kind which repeats.
    Open(10,11);
    const int64 Fault=Put(TEXT("diagnostics"),TEXT("blueprint"),10.1).Seq;
    for (int32 I=0; I<130; ++I) Put(TEXT("diagnostics"),I%2 ? TEXT("warning") : TEXT("ensure"),10.2);
    Door(10.3,!Opens);
    W.Write(C,B,B->End);
    Open(11,12);
    const int64 Mark=Put(TEXT("markers"),TEXT("bookmark"),11.1).Seq;
    Gate(TEXT("bookmark"),11.1,false,Mark);
    const int64 Hit=Put(TEXT("contacts"),TEXT("block"),11.2).Seq;
    const int64 Shut=Gate(TEXT("incident"),11.2,false,Hit);
    const int64 Locked=Door(11.3,true);
    // A gap in this track ends the comparison, and a value of another world was never the same door.
    B->Record(TEXT("state"),TEXT("frame_limit"),11.5,1);
    for (double Time:{11.4,11.6})
    {
        auto& E=Put(TEXT("state"),TEXT("state"),Time);
        E.Detail=MakeShared<FJsonObject>();
        E.Detail->SetStringField(TEXT("object"),TEXT("Hero"));
        E.Detail->SetStringField(TEXT("field"),TEXT("Mode"));
        E.Detail->SetStringField(TEXT("value"),Time<11.5 ? TEXT("walk") : TEXT("swim"));
    }
    auto& Idle=Put(TEXT("actions"),TEXT("value"),11.7);
    Idle.Action=TEXT("Use");
    const int64 Before=Idle.Seq;
    W.Write(C,B,B->End);
    Open(12,13);
    for (const TCHAR* Kind:{TEXT("sample"),TEXT("snapshot"),TEXT("axis"),TEXT("probe"),TEXT("state")})
        for (int32 I=0; I<3; ++I) Put(TEXT("environment"),Kind,12.1);
    for (int32 I=0; I<5; ++I) Put(TEXT("anim"),TEXT("custom"),12.2);
    const int64 Custom=Seq;
    const int64 Montage=Put(TEXT("anim"),TEXT("montage_start"),12.2).Seq;
    auto& Press=Put(TEXT("keys"),TEXT("down"),12.3);
    Press.Action=TEXT("E");
    const int64 Key=Press.Seq;
    auto& Used=Put(TEXT("actions"),TEXT("value"),12.3);
    Used.Action=TEXT("Use");
    Used.Position=FVector::ForwardVector;
    const int64 After=Used.Seq;
    const int64 Last=Put(TEXT("contacts"),TEXT("block"),12.4).Seq;
    const int64 Opened=Gate(TEXT("incident"),12.4,true,Last);
    const int64 Unlocked=Door(12.5,!Opens);
    Door(12.6,Opens,TEXT("another"));
    const int64 Newest=Seq;
    W.Write(C,B,B->End);
    // Another body: nothing from before it may be compared. This checkpoint is then damaged.
    Open(13,14,2);
    auto& Again=Put(TEXT("actions"),TEXT("value"),13.1);
    Again.Action=TEXT("Use");
    Put(TEXT("fx"),TEXT("activated"),13.2);
    W.Write(C,B,B->End);
    W.Finish(C,14,0,0,0);
    W.Shutdown();
    FReceipt Result;
    FBytes Journal,Blocks;
    const bool Read=W.Receive(Result) && Result.bPrivatePrefix &&
        FFileHelper::LoadFileToArray(Journal,*(C->Root/TEXT("journal.bin"))) &&
        FFileHelper::LoadFileToArray(Blocks,*(C->Root/TEXT("blocks.bin")));
    IFileManager::Get().DeleteDirectory(*C->Root,false,true);
    auto Fail=[&](const TCHAR* What,const FString& Seen=FString()){
        UE_LOG(LogTemp,Error,TEXT("PW_JOURNAL evidence %s %s"),What,*Seen);
        return false;
    };
    if (!Read) return Fail(TEXT("not kept"));
    TArray<int32> Frames;
    for (int32 At=sizeof(Storage::Prefix); At<Journal.Num();)
    {
        Frames.Add(At);
        FEnvelope H;
        FMemory::Memcpy(&H,Journal.GetData()+At,sizeof(H));
        At+=sizeof(H)+H.Length;
    }
    if (Frames.Num()!=6) return Fail(TEXT("frames"),LexToString(Frames.Num()));
    auto List=[](const FReplay& R){
        FString Out;
        const auto All=R.Evidence.Json(R.State);
        for (const auto& Row:All->GetArrayField(TEXT("recent")))
        {
            const auto& Item=Row->AsObject();
            const auto Block=int32(Item->GetNumberField(TEXT("block")));
            // The reference names the block which holds the row.
            FData Entry;
            if (!R.Index.IsValidIndex(Block) ||
                !Decode(FBytes(reinterpret_cast<const uint8*>(*R.Index[Block].Json),R.Index[Block].Json.Len()),Entry) ||
                Field(Entry,TEXT("track"))!=Field(Item,TEXT("track")) ||
                Entry->GetNumberField(TEXT("first"))>Item->GetNumberField(TEXT("seq")) ||
                Entry->GetNumberField(TEXT("last"))<Item->GetNumberField(TEXT("seq"))) Out+=TEXT("misplaced ");
            Out+=FString::Printf(TEXT("%lld "),int64(Item->GetNumberField(TEXT("seq"))));
        }
        Out+=TEXT("|");
        for (const auto& Pair:All->GetArrayField(TEXT("changes")))
            Out+=FString::Printf(TEXT(" %lld>%lld"),int64(Pair->AsArray()[0]->AsObject()->GetNumberField(TEXT("seq"))),
                int64(Pair->AsArray()[1]->AsObject()->GetNumberField(TEXT("seq"))));
        return Out;
    };
    auto Replayed=[&](const FBytes& J,const FBytes& D){
        FMemoryReader Stream(J),Data(D);
        return Replay(Stream,Data,C->Id,ProjectIdentity());
    };
    // The older exception keeps its place beside the newest warning. Unchanged, the door is no change.
    FString Expected=FString::Printf(TEXT("%lld %lld %lld %lld %lld %lld %lld %lld %lld |"),
        Fault,Fault+130,Mark,Mark+1,Custom,Montage,Key,Last,Opened);
    Expected=Expected.Replace(TEXT(" |"),*FString::Printf(TEXT(" %lld | %lld>%lld %lld>%lld"),Newest,Before,After,Shut,Opened));
    if (Opens) Expected+=FString::Printf(TEXT(" %lld>%lld"),Locked,Unlocked);
    const FBytes Prefix(Journal.GetData(),Frames[4]);
    const auto Whole=Replayed(Prefix,Blocks);
    if (Whole.Seals!=3 || List(Whole)!=Expected) return Fail(TEXT("chosen"),List(Whole)+TEXT(" expected ")+Expected);
    FBytes Bad=Blocks;
    Bad.Last()^=1;
    const auto Damaged=Replayed(Journal,Bad);
    if (Damaged.Result!=EResult::Damaged || Damaged.Seals!=3 || List(Damaged)!=Expected)
        return Fail(TEXT("refused checkpoint"),List(Damaged));
    const auto Full=Replayed(Journal,Blocks);
    if (Full.Seals!=4 || List(Full)==Expected || !List(Full).EndsWith(Expected.Mid(Expected.Find(TEXT("|")))))
        return Fail(TEXT("another body"),List(Full));
    if (!ReopenTrial(*C,Prefix,Blocks,Opens ? TEXT("door_opens") : TEXT("door_stays"),nullptr,true))
        return Fail(TEXT("recovery"));
    UE_LOG(LogTemp,Display,TEXT("PW_JOURNAL EVIDENCE opens=%d %s"),int32(Opens),*Expected);
    return true;
}

static bool ManualReopen(bool Dropped=false)
{
    // Divided by multiplying with 1e-6, neither this end nor the bookmark gives the nearest double.
    constexpr double End=12.2;
    FClipWriter W;
    auto C=SaveClip(W,11.75,0,2);
    C->Mode=TEXT("Manual");
    C->Detail=TEXT("Full");
    C->RequestedSeconds=0;
    C->Mark=0;
    W.TrialWriteFault(10);
    if (Dropped)
    {
        C->MarkerSeq=0;
        C->Gaps.Add(TEXT("markers"),2);
        C->LossWindows.FindOrAdd(TEXT("markers")).Include(TEXT("frame_limit"),11.1,11.1);
        C->LossWindows.FindOrAdd(TEXT("markers")).Include(TEXT("frame_limit"),End,End);
        W.Write(C,SaveBlock(10,End,{{10.1,TEXT("bookmark"),1}}),End);
    }
    else W.Write(C,SaveBlock(10,End,{{10.1,TEXT("bookmark"),1},{11.8,TEXT("stop"),2}}),End);
    W.Finish(C,End,0,0,0);
    W.Shutdown();
    FReceipt Result;
    FBytes J,B,M;
    if (!W.Receive(Result) || !Result.bPrivatePrefix ||
        !FFileHelper::LoadFileToArray(J,*(C->Root/TEXT("journal.bin"))) ||
        !FFileHelper::LoadFileToArray(B,*(C->Root/TEXT("blocks.bin"))) ||
        !FFileHelper::LoadFileToArray(M,*(C->Root/TEXT("manifest.json.part")))) return false;
    IFileManager::Get().DeleteDirectory(*C->Root,false,true);
    if (Dropped) return ReopenTrial(*C,J,B,TEXT("dropped"),&M);
    if (!ReopenTrial(*C,J,B,TEXT("manual"),&M)) return false;
    int32 Pos=sizeof(Storage::Prefix);
    for (int32 I=0; I<2; ++I)
    {
        FEnvelope H;
        if (J.Num()-Pos<int32(sizeof(H))) return false;
        FMemory::Memcpy(&H,J.GetData()+Pos,sizeof(H));
        Pos+=sizeof(H)+H.Length;
    }
    if (Pos>=J.Num()) return false;
    J.SetNum(Pos);
    return ReopenTrial(*C,J,B,TEXT("existing"),&M) && ReopenTrial(*C,J,B,TEXT("dual"),&M) &&
        ReopenTrial(*C,J,B,TEXT("manualprefix"),nullptr,true);
}

// An editor killed after it staged the manifest and before its final frame: the data is published, the frame is not
// there or torn, and the staged file can be of any length.
static bool StagedTrial()
{
    FClipWriter W;
    auto C=SaveClip(W,12,0,3);
    W.TrialWriteFault(10);
    W.Write(C,SaveBlock(10,11,{{10.5,TEXT("bookmark"),1}}),12);
    W.Write(C,SaveBlock(11,12,{{11.5,TEXT("bookmark"),2},{12,TEXT("save"),3}}),12);
    W.Finish(C,12,0,0,0);
    W.Shutdown();
    FReceipt Result;
    FBytes J,B,M;
    const bool Read=W.Receive(Result) && Result.bPrivatePrefix &&
        FFileHelper::LoadFileToArray(J,*(C->Root/TEXT("journal.bin"))) &&
        FFileHelper::LoadFileToArray(B,*(C->Root/TEXT("blocks.bin"))) &&
        FFileHelper::LoadFileToArray(M,*(C->Root/TEXT("manifest.json.part")));
    IFileManager::Get().DeleteDirectory(*C->Root,false,true);
    TArray<int32> Frames;
    for (int32 At=sizeof(Storage::Prefix); Read && At<J.Num();)
    {
        Frames.Add(At);
        FEnvelope H;
        FMemory::Memcpy(&H,J.GetData()+At,sizeof(H));
        At+=sizeof(H)+H.Length;
    }
    if (Frames.Num()!=4) return false;
    const FBytes Whole(J.GetData(),Frames[3]),Torn(J.GetData(),Frames[3]+40),One(J.GetData(),Frames[2]),
        Header(J.GetData(),Frames[1]),Short(B.GetData(),8),Piece(M.GetData(),10);
    FBytes Bad=B;
    Bad.Last()^=1;
    auto Try=[&](const TCHAR* Case,const FBytes& Journal,const FBytes& Blocks,const FBytes& Stage){
        if (ReopenTrial(*C,Journal,Blocks,FString(TEXT("staged_"))+Case,&Stage)) return true;
        UE_LOG(LogTemp,Error,TEXT("PW_JOURNAL staged %s"),Case);
        return false;
    };
    // Every case runs, so that one report names all which fail.
    bool Good=Try(TEXT("discard"),Whole,B,M);
    Good&=Try(TEXT("space"),One,B,M);
    Good&=Try(TEXT("unknown"),One,Short,M);
    Good&=Try(TEXT("uncommitted"),Header,B,M);
    for (const TCHAR* Point:{TEXT("unstaged"),TEXT("preserve"),TEXT("copy"),TEXT("blocks"),TEXT("published"),TEXT("cleaned")})
        Good&=Try(Point,One,B,M);
    Good&=Try(TEXT("json"),Torn,B,Piece);
    Good&=Try(TEXT("ready"),J,Bad,M);       // A damaged checkpoint hides whatever follows it, the final frame too.
    UE_LOG(LogTemp,Display,TEXT("PW_JOURNAL STAGED passed=%d"),int32(Good));
    return Good;
}

bool Leave(FString& Id,ELeft Kind,FClipWriter* Into)
{
    FString Folder;
    {
        FClipWriter Own;
        FClipWriter& W=Into ? *Into : Own;
        auto C=SaveClip(W,11.75,0,2);
        C->Mode=TEXT("Manual");
        C->Detail=TEXT("Full");
        C->RequestedSeconds=0;
        C->Mark=0;
        W.TrialWriteFault(10);
        // A non-binary duration exercises the Saved clips time check under /fp:fast.
        const double End=Kind==ELeft::Checkpoint ? 12.2 : 12.;
        W.Write(C,SaveBlock(10,End,{{10.5,TEXT("bookmark"),1},{11.8,TEXT("stop"),2}}),End);
        W.Finish(C,End,0,0,0);
        Folder=C->Root;
        Id=C->Id;
        if (Into) return Kind==ELeft::Complete;
        W.Shutdown();
        FReceipt Result;
        if (!W.Receive(Result) || !Result.bPrivatePrefix) return false;
    }
    if (Kind==ELeft::Complete) return true;
    if (Kind==ELeft::Published)
        return IFileManager::Get().Move(*(Folder/TEXT("manifest.json")),*(Folder/TEXT("manifest.json.part")),false);
    // Keep the header and the checkpoint, as if the editor had ended before the final frame.
    FBytes J;
    const FString Path=Folder/TEXT("journal.bin");
    if (!FFileHelper::LoadFileToArray(J,*Path)) return false;
    int32 Pos=sizeof(Storage::Prefix);
    for (int32 I=0; I<2; ++I)
    {
        FEnvelope H;
        if (J.Num()-Pos<int32(sizeof(H))) return false;
        FMemory::Memcpy(&H,J.GetData()+Pos,sizeof(H));
        Pos+=sizeof(H)+H.Length;
    }
    if (Pos>=J.Num()) return false;
    J.SetNum(Pos);
    if (!FFileHelper::SaveArrayToFile(J,*Path) || !IFileManager::Get().Delete(*(Folder/TEXT("manifest.json.part")))) return false;
    if (Kind!=ELeft::Unproven) return true;
    FBytes Data;
    const FString Blocks=Folder/TEXT("blocks.bin");
    return FFileHelper::LoadFileToArray(Data,*Blocks) && Data.Num()>8 &&
        FFileHelper::SaveArrayToFile(FBytes(Data.GetData(),8),*Blocks);
}

// The list shows the newest first, so they are left in the opposite order, a second apart.
bool LeaveEach()
{
    if (!FPaths::GetCleanFilename(FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA"))).StartsWith(TEXT("PWPanelCheck-")))
        return false;
    for (const auto& Each:{MakeTuple(ELeft::Unproven,TEXT("discard")),MakeTuple(ELeft::Published,TEXT("cleanup")),
        MakeTuple(ELeft::Complete,TEXT("finish")),MakeTuple(ELeft::Checkpoint,TEXT("recover"))})
    {
        FString Id;
        if (!Leave(Id,Each.Get<0>())) return false;
        UE_LOG(LogTemp,Display,TEXT("PW_LEFT %s %s"),Each.Get<1>(),*Id);
        FPlatformProcess::Sleep(1.1f);
    }
    return true;
}

// Saves which share history, kept by a manifest which cannot be published. Every cut of each journal says
// how much it proves about the press, and planted claims are refused.
static bool PressTrials()
{
    const auto One=SaveBlock(10,11,{{10.5,TEXT("bookmark"),1}});
    const auto Two=SaveBlock(11,12,{{11.5,TEXT("bookmark"),2},{12,TEXT("save"),3}});
    const auto Three=SaveBlock(12,13,{{12.5,TEXT("bookmark"),4},{13,TEXT("save"),5}});
    const auto Four=SaveBlock(13,15,{{14,TEXT("bookmark"),6}});
    const auto Five=SaveBlock(15,17,{{15.5,TEXT("bookmark"),7}});
    // A press on a boundary: one block ends at it and the marker's row opens the next.
    const auto Before=SaveBlock(11,12,{{11.5,TEXT("bookmark"),2}});
    const auto After=SaveBlock(12,13,{{12,TEXT("save"),3}});
    struct FSave
    {
        const TCHAR* Name;
        double Press,Tail,End;
        int64 Marker;
        int32 PressSeal;                // The checkpoint which holds the marker's row, counted from 1.
        TArray<TSharedPtr<FChunk>> Blocks;
        TArray<int64> Ends;
    };
    const FSave Saves[]={
        {TEXT("no tail"),12,0,12,3,2,{One,Two},{1000000,2000000}},
        {TEXT("full tail"),13,3,16,5,3,{One,Two,Three,Four,Five},{1000000,2000000,3000000,5000000,6000000}},
        {TEXT("short tail"),13,3,14,5,3,{One,Two,Three,Four},{1000000,2000000,3000000,4000000}},
        {TEXT("after play"),13,0,13,0,0,{One,Two,Three},{1000000,2000000,3000000}},
        {TEXT("boundary"),12,0,12,3,3,{One,Before,After},{1000000,2000000,2000000}}};
    int32 Cuts=0;
    for (const auto& Save:Saves)
    {
        FClipWriter W;
        auto C=SaveClip(W,Save.Press,Save.Tail,Save.Marker);
        W.TrialWriteFault(10);
        for (const auto& Block:Save.Blocks) W.Write(C,Block,Block->End<=Save.Press ? Save.Press : Save.End);
        W.Finish(C,Save.End,0,0,0);
        W.Shutdown();
        FReceipt Result;
        FBytes Journal,Blocks;
        const bool Read=W.Receive(Result) && Result.bPrivatePrefix && Result.Error==TEXT("manifest_write_failed") &&
            FFileHelper::LoadFileToArray(Journal,*(C->Root/TEXT("journal.bin"))) &&
            FFileHelper::LoadFileToArray(Blocks,*(C->Root/TEXT("blocks.bin")));
        IFileManager::Get().DeleteDirectory(*C->Root,false,true);
        auto Fail=[&](const TCHAR* What,int32 At){
            UE_LOG(LogTemp,Error,TEXT("PW_JOURNAL save %s %s %d"),Save.Name,What,At);
            return false;
        };
        if (!Read) return Fail(TEXT("not kept"),0);
        auto Run=[&](const FBytes& J){
            FMemoryReader Stream(J),Data(Blocks);
            return Replay(Stream,Data,C->Id,ProjectIdentity());
        };
        const int64 Pressed=Micros(Save.Press-10);
        const int32 Seals=Save.Ends.Num();
        auto Expect=[&](int32 Count){
            if (!Save.Marker) return EPress::PostPlay;
            if (Count>=Save.PressSeal) return EPress::Verified;
            return Count && Save.Ends[Count-1]>=Pressed ? EPress::Unverified : EPress::BeforePress;
        };
        const auto Whole=Run(Journal);
        if (Whole.Result!=EResult::Final || Whole.Seals!=Seals || Whole.Press!=Expect(Seals) ||
            Whole.Ends.Last()!=Save.Ends.Last()) return Fail(TEXT("whole"),int32(Whole.Result));
        TArray<int32> Frames;
        for (int32 At=sizeof(Storage::Prefix); At<Journal.Num();)
        {
            Frames.Add(At);
            FEnvelope H;
            FMemory::Memcpy(&H,Journal.GetData()+At,sizeof(H));
            At+=sizeof(H)+H.Length;
        }
        if (Frames.Num()!=Seals+2) return Fail(TEXT("frames"),Frames.Num());
        if (&Save==&Saves[0] || &Save==&Saves[3] || &Save==&Saves[4])
        {
            const bool Boundary=&Save==&Saves[4];
            const FString Label=Boundary ? TEXT("unverified") : Save.Marker ? TEXT("verified") : TEXT("post_play");
            if (!ReopenTrial(*C,FBytes(Journal.GetData(),Frames[Boundary ? Seals : Seals+1]),Blocks,Label,nullptr,true))
                return Fail(TEXT("recovery"),0);
            if (&Save==&Saves[0])
            {
                const FBytes Cut(Journal.GetData(),Frames[2]);
                if (!ReopenTrial(*C,Cut,Blocks,TEXT("before_press"),nullptr,true)) return Fail(TEXT("before"),0);
                for (const TCHAR* Case:{TEXT("preserve"),TEXT("copy"),TEXT("blocks"),TEXT("json"),TEXT("ready"),
                    TEXT("published"),TEXT("cleaned"),TEXT("space"),TEXT("invalid"),TEXT("foreign"),TEXT("grant"),TEXT("discard"),TEXT("stale"),TEXT("tampered")})
                    if (!ReopenTrial(*C,Cut,Blocks,Case)) return Fail(Case,0);
                FBytes Short(Blocks.GetData(),8);
                if (!ReopenTrial(*C,Cut,Short,TEXT("unknown"))) return Fail(TEXT("unknown"),0);
                if (!ReopenTrial(*C,FBytes(Journal.GetData(),Frames[1]),Blocks,TEXT("uncommitted")))
                    return Fail(TEXT("uncommitted"),0);
                if (!ReopenTrial(*C,Cut,{},TEXT("absent"))) return Fail(TEXT("absent"),0);
                if (!ReopenTrial(*C,FBytes(Journal.GetData(),Frames[1]),{},TEXT("empty"))) return Fail(TEXT("empty"),0);
            }
        }
        for (int32 I=0; I<Frames.Num(); ++I)
        {
            const int32 End=Frames.IsValidIndex(I+1) ? Frames[I+1] : Journal.Num();
            for (int32 Cut:{Frames[I],Frames[I]+1,Frames[I]+36,End-1})
            {
                const auto R=Run(FBytes(Journal.GetData(),Cut));
                const int32 Count=FMath::Max(0,I-1);
                ++Cuts;
                if (!I ? R.Save || R.Press!=EPress::None : R.Seals!=Count || R.Press!=Expect(Count))
                    return Fail(TEXT("cut"),Cut);
            }
        }
        auto Planted=[&](int32 Frame,TFunctionRef<void(FJsonObject&)> Change,EResult Wanted,EPress Press){
            FBytes J;
            if (!Rewrite(Journal,Frame,Change,J)) return false;
            const auto R=Run(J);
            return R.Result==Wanted && R.Press==Press;
        };
        // The flag alone proves nothing, and the row alone is not enough.
        const EPress Refused=Save.Marker ? EPress::BeforePress : EPress::PostPlay;
        if (!Planted(1,[](FJsonObject& F){ F.SetBoolField(TEXT("press"),true); },EResult::BadJournal,Refused))
            return Fail(TEXT("flag without its row"),1);
        if (Save.Marker && !Planted(Save.PressSeal,[](FJsonObject& F){ F.RemoveField(TEXT("press")); },
            EResult::Final,EPress::Unverified)) return Fail(TEXT("row without its flag"),Save.PressSeal);
        // Another save's marker in the shared history is not this save's press.
        if (Save.Marker==5 && !Planted(2,[](FJsonObject& F){ F.SetBoolField(TEXT("press"),true); },
            EResult::BadJournal,EPress::BeforePress)) return Fail(TEXT("another marker"),2);
        // A checkpoint may end at the tail's end and not a microsecond past it.
        const int64 Limit=Pressed+int64(Save.Tail)*1000000;
        if (Save.Ends.Last()==Limit)
        {
            if (!Planted(Seals,[Limit](FJsonObject& F){ F.SetNumberField(TEXT("to"),double(Limit+1)); },
                EResult::BadJournal,Expect(Seals-1))) return Fail(TEXT("past its tail"),Seals);
        }
        // Only a save made after Play has no marker, and it says so.
        auto Lie=[&](const TCHAR* Field,double Value){
            return Planted(0,[&](FJsonObject& F){
                auto Object=F.GetObjectField(TEXT("save"));
                if (FCString::Strcmp(Field,TEXT("marker"))) Object->SetBoolField(Field,Value!=0);
                else Object->SetNumberField(Field,Value);
            },EResult::BadJournal,EPress::None);
        };
        if (!Planted(0,[](FJsonObject& F){ F.RemoveField(TEXT("save")); },EResult::BadJournal,EPress::None) ||
            !Lie(TEXT("after_play"),Save.Marker ? 1 : 0) || (Save.Marker && !Lie(TEXT("marker"),0)))
            return Fail(TEXT("header"),0);
    }
    UE_LOG(LogTemp,Display,TEXT("PW_JOURNAL PRESS saves=%d cuts=%d"),int32(UE_ARRAY_COUNT(Saves)),Cuts);
    return true;
}

// A save is whole or nothing while it is written. Once it is all written and checkpointed, it keeps its files.
static bool KeepTrials()
{
    // 1 fails inside a record, 2 passes the index limit and 4 runs out of capture budget. The others fail later.
    for (int32 Trial:{1,2,4,103,107,108,110,120})
    {
        const int32 Fault=Trial>100 ? Trial-100 : Trial==1 ? 1 : 0;
        const bool Kept=Trial>100;
        FClipWriter W;
        auto C=SaveClip(W,12,0,3);
        if (Fault) W.TrialWriteFault(Fault,1);
        if (Trial==2) W.TrialIndexLimit(1);
        W.Write(C,SaveBlock(10,11,{{10.5,TEXT("bookmark"),1}}),12);
        W.Write(C,SaveBlock(11,12,{{11.5,TEXT("bookmark"),2},{12,TEXT("save"),3}}),12);
        if (Trial==4) W.FailCapacity(C);
        W.TrialDrain();
        // A refusal takes the journal with it, before the save is finished.
        const bool Journaled=IFileManager::Get().FileExists(*(C->Root/TEXT("journal.bin")));
        const FString Refusal=Trial==1 ? TEXT("block_write_failed") : Trial==2 ? TEXT("index_limit") : TEXT("capture_budget");
        const bool Withdrawn=Kept || (!C->Data && !C->JournalLease->Space->Data && C->Error==Refusal &&
            Storage::Missing(*(C->Root/TEXT("blocks.bin.part"))) && Storage::Missing(*(C->Root/TEXT("blocks.bin"))));
        W.Finish(C,12,0,0,0);
        W.TrialDrain();
        if (Fault==20) { W.TrialTick(FPlatformTime::Seconds()+4); W.Shutdown(); }
        FReceipt Result;
        bool Good=Withdrawn && Journaled==Kept && W.Receive(Result) &&
            (Kept ? !Result.Error.IsEmpty() : Result.Error==Refusal) && Result.bPrivatePrefix==Kept &&
            IFileManager::Get().DirectoryExists(*C->Root)==Kept &&
            (IFileManager::Get().FileSize(*(C->Root/TEXT("journal.bin")))>0)==Kept;
        if (Good && Trial==108)
        {
            Storage::Reservation Owner;
            Owner.Root=*Native(FPaths::GetPath(C->Root));
            Owner.Folder=*Native(C->Root);
            Storage::Candidate Expected;
            const auto& Generation=C->JournalLease->Generation;
            const FString Path=C->Root/TEXT("journal.bin");
            FBytes Original,Changed,After;
            Good=FFileHelper::LoadFileToArray(Original,*Path) &&
                Rewrite(Original,0,[](FJsonObject& Body){ Body.SetStringField(TEXT("mode"),TEXT("Bogus")); },Changed) &&
                FFileHelper::SaveArrayToFile(Changed,*Path) &&
                Expected.Inspect(Owner.Folder,Storage::Blocks::Final)==Storage::Result::Ok &&
                Claim(Owner,Expected,Generation,C->Id,ProjectIdentity())==Storage::Result::Identity &&
                FFileHelper::LoadFileToArray(After,*Path) && After==Changed &&
                FFileHelper::SaveArrayToFile(Original,*Path) &&
                Expected.Inspect(Owner.Folder,Storage::Blocks::Final)==Storage::Result::Ok &&
                Claim(Owner,Expected,Generation,C->Id,ProjectIdentity()+TEXT("other"))==Storage::Result::Identity &&
                Claim(Owner,Expected,Generation,C->Id,ProjectIdentity())==Storage::Result::Ok &&
                Owner.Granted==56 && Owner.Data;
        }
        if (Good && (Trial==108 || Trial==110))
        {
            FBytes J,B,M;
            Good=FFileHelper::LoadFileToArray(J,*(C->Root/TEXT("journal.bin"))) &&
                FFileHelper::LoadFileToArray(B,*(C->Root/TEXT("blocks.bin")));
            if (Good && Trial==108)
                Good=ReopenTrial(*C,J,B,TEXT("rename")) && ReopenTrial(*C,J,B,TEXT("mismatch")) &&
                    ReopenTrial(*C,J,B,TEXT("late")) && ReopenTrial(*C,J,B,TEXT("retire"));
            if (Good && Trial==110)
            {
                Good=FFileHelper::LoadFileToArray(M,*(C->Root/TEXT("manifest.json.part"))) &&
                    ReopenTrial(*C,J,B,TEXT("finish"),&M);
                if (Good)
                {
                    M.Pop();
                    Good=ReopenTrial(*C,J,B,TEXT("badfinish"),&M);
                }
            }
        }
        IFileManager::Get().DeleteDirectory(*C->Root,false,true);
        if (!Good)
        {
            UE_LOG(LogTemp,Error,TEXT("PW_JOURNAL keep %d %s"),Trial,*Result.Error);
            return false;
        }
        UE_LOG(LogTemp,Display,TEXT("PW_JOURNAL KEEP trial=%d kept=%d error=%s"),Trial,int32(Kept),*Result.Error);
    }
    return true;
}

// Use the real encoder to create each kind of Keys evidence. Re-sign the
// opening frame with Keys disabled while leaving the checkpoint unchanged.
static bool HistoryKeys()
{
    FClipWriter Writer;
    for (int32 Trial=0; Trial<3; ++Trial)
    {
        auto C=MakeShared<FClip>();
        C->Metadata.Pool=Writer.Budget;
        C->Id=FGuid::NewGuid().ToString(EGuidFormats::Digits).Left(16).ToLower();
        C->Mode=C->Detail=TEXT("Lite");
        C->bCreated=C->bKeys=true;
        C->Start=10;
        C->JournalLease=MakeShared<FLease>();
        auto& Lease=*C->JournalLease;
        Lease.Segment=true;
        Lease.Generation=FGuid::NewGuid();
        Storage::Prefix Prefix;
        Prefix.Kind=3;
        FMemory::Memcpy(Prefix.Generation,&Lease.Generation,16);
        Lease.Frames.Append(reinterpret_cast<const uint8*>(&Prefix),sizeof(Prefix));
        auto Header=Identity(*C);
        Header->SetStringField(TEXT("identity"),ProjectIdentity());
        Header->SetStringField(TEXT("captured_utc"),FDateTime::UtcNow().ToIso8601());
        Header->SetNumberField(TEXT("history_version"),1);
        Header->SetNumberField(TEXT("start"),10);
        Header->SetBoolField(TEXT("keys"),true);
        if (!Lease.Append(1,Header,0)) return false;
        auto Block=MakeShared<FChunk>();
        Block->Start=10;
        Block->End=12;
        if (Trial==0)
        {
            auto& E=Block->Rows.AddDefaulted_GetRef();
            E.Seq=1;
            E.Track=TEXT("keys");
            E.Kind=TEXT("down");
            E.Source=TEXT("trial");
            E.Time=E.Last=11;
            E.Action=TEXT("W");
        }
        else if (Trial==1) Block->Keys.Add(TEXT("W"));
        else Block->Record(TEXT("keys"),TEXT("frame_limit"),11,1);
        Writer.Write(C,Block,12);
        Writer.TrialDrain();
        FMemoryReader Stream(Lease.Frames),Data(Lease.Records);
        const auto Good=Replay(Stream,Data,C->Id,ProjectIdentity());
        if (Good.Result!=EResult::Prefix || Good.Seals!=1 || !Good.History ||
            (Trial==2 ? !Good.State->GetObjectField(TEXT("gaps"))->HasField(TEXT("keys")) :
                Good.Index.Num()!=1 || Good.Index[0].Track!=TEXT("keys"))) return false;
        FBytes Off;
        if (!Rewrite(Lease.Frames,0,[](FJsonObject& Opening){Opening.SetBoolField(TEXT("keys"),false);},Off)) return false;
        FMemoryReader Mutated(Off),Same(Lease.Records);
        const auto Bad=Replay(Mutated,Same,C->Id,ProjectIdentity());
        if (!Bad.Header || Bad.Seals || Bad.Playable() ||
            Bad.Result!=(Trial==2 ? EResult::BadJournal : EResult::Damaged)) return false;
    }
    UE_LOG(LogTemp,Display,TEXT("PW_HISTORY Keys off rejected row, baseline and loss"));
    return true;
}

bool Corpus()
{
    if (!HistoryKeys()) return false;
    FClipWriter W;
    for (int32 Trial=0; Trial<4; ++Trial)
    {
        auto C=MakeShared<FClip>();
        C->Metadata.Pool=W.Budget;
        C->Id=FGuid::NewGuid().ToString(EGuidFormats::Digits).Left(16).ToLower();
        C->Root=FClipWriter::Directory()/C->Id;
        C->Project=FApp::GetProjectName();
        C->Map=Trial==3 ? TEXT("JournalSweep") : Trial==0 ? TEXT("JournalOwnership") : TEXT("JournalEdges");
        C->World=TEXT("game");
        C->CapturedUtc=FDateTime::UtcNow().ToIso8601();
        C->Mode=TEXT("Manual");
        C->Detail=TEXT("Full");
        C->bKeys=Trial!=0 && Trial!=3;
        if (Trial==3)
        {
            C->Detail=TEXT("Custom");
            C->Policy=MakeShared<FJsonObject>();
            for (const auto& O:HistoryOptions) C->Policy->SetStringField(O.Track,O.Full);
            C->Policy->SetStringField(TEXT("markers"),TEXT("on"));
            C->Policy->SetStringField(TEXT("keys"),TEXT("off"));
        }
        C->Start=10;
        int64 Seq=0;
        for (int32 I=0; I<3; ++I)
        {
            auto B=MakeShared<FChunk>();
            B->Start=I ? 11 : 10;
            B->End=I==2 ? 11.0000002 : 11;
            B->Possession=Trial==0 ? I : 1+I;
            if (Trial==0 && !I) B->RecordSpan(TEXT("motion"),TEXT("frame_limit"),9.9,10.3,2);
            auto Put=[&](FName Track,FName Kind,double Time)->FObservation&{
                auto& E=B->Rows.AddDefaulted_GetRef();
                E.Seq=++Seq;
                E.Track=Track; E.Kind=Kind; E.Source=TEXT("test");
                E.Time=E.Last=Time;
                return E;
            };
            if (I==0)
            {
                Put(TEXT("motion"),TEXT("sample"),10.1);
                Put(TEXT("markers"),TEXT("start"),10.2);
            }
            else if (I==1)
            {
                Put(TEXT("motion"),TEXT("sample"),11);
                Put(TEXT("actors"),TEXT("travel"),11).Last=10.3;
                if (Trial==3) B->Pad.Add(TEXT("Gamepad_LeftX"),.5f);
                else
                {
                    auto Warning=[&](){
                        auto& E=Put(TEXT("diagnostics"),TEXT("warning"),10.5015);
                        E.Source=TEXT("process_log");
                        E.Detail=MakeShared<FJsonObject>();
                        E.Detail->SetStringField(TEXT("message"),TEXT("repeat"));
                    };
                    Warning();
                    for (int32 K=0; K<29+Trial; ++K)
                        Put(TEXT("markers"),FName(*FString::Printf(TEXT("kind%d"),K)),11);
                    Put(TEXT("markers"),TEXT("start"),11);
                    Warning();
                    for (int32 K=0; K<126+Trial; ++K)
                    {
                        auto& E=Put(TEXT("diagnostics"),TEXT("start"),10.5025);
                        E.Detail=MakeShared<FJsonObject>();
                        E.Detail->SetStringField(TEXT("object"),FString::FromInt(K));
                    }
                }
            }
            else
            {
                for (int32 N=0; N<9; ++N)
                    B->ActionsConflict.Observe(FName(*FString::FromInt(N)),11);
                B->Record(TEXT("contacts"),TEXT("frame_limit"),10.5,2);
            }
            W.Write(C,B,B->End);
        }
        W.Finish(C,11.0000002,0,0,0);
        W.Shutdown();
        FReceipt Result;
        if (!W.Receive(Result) || !Result.Error.IsEmpty() || Result.bProtectionFailed ||
            C->Timeline.Num()!=(Trial==3 ? 0 : FMath::Min(128,127+Trial)) ||
            (Trial!=3 && C->Highlights.Num()!=FMath::Min(32,31+Trial))) return false;
        W.Remove({C->Id});
        W.Shutdown();
    }
    return PublicationTrials() && PressTrials() && KeepTrials() && ManualReopen() && ManualReopen(true) &&
        EvidenceTrial(true) && EvidenceTrial(false) && StagedTrial();
}
