// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Interrupted recordings through the recorder's own review state, Share and Remove, in the panel check's isolated
// store. The staged Reader, run as another process, says what an agent could read at each step.
static TSharedPtr<SButton> FindButton(SWidget& Widget,const TCHAR* Text)
{
    FChildren* Children=Widget.GetChildren();
    for (int32 I=0; I<Children->Num(); ++I)
    {
        const TSharedRef<SWidget> Child=Children->GetChildAt(I);
        if (Widget.GetType()==FName(TEXT("SButton")) && Child->GetType()==FName(TEXT("STextBlock")) &&
            StaticCastSharedRef<STextBlock>(Child)->GetText().ToString()==Text)
            return StaticCastSharedRef<SButton>(Widget.AsShared());
        if (auto Found=FindButton(*Child,Text)) return Found;
    }
    return nullptr;
}

static bool ReviewTrial(FAutomationTestBase& Test,TFunctionRef<FString(FRecorder&)> Badge)
{
    using namespace Recovery;
    using Storage::Result;
    auto& Files=IFileManager::Get();
    const FString Store=FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA"));
    const FString Root=FClipWriter::Directory();
    const FString Reader=Store/TEXT("Reader/cli/pw.py");
    FString Python;
    if (!FParse::Value(FCommandLine::Get(),TEXT("PawnWirePython="),Python) || !Files.FileExists(*Reader))
    {
        Test.AddError(TEXT("the review trial needs Python and the staged Reader"));
        return false;
    }
    int32 Step=0;
    auto Check=[&](const TCHAR* What,bool Good){
        ++Step;
        if (!Good) Test.AddError(FString::Printf(TEXT("PW_REVIEW step %d failed: %s"),Step,What));
        return Good;
    };
    // Exit code 0 and the reply, or the Reader's refusal.
    auto Read=[&](const FString& Args,FString& Out){
        int32 Code=-1;
        FString Error;
        Out.Reset();    // ExecProcess appends.
        FPlatformProcess::ExecProcess(*Python,*(TEXT("-B \"")+Reader+TEXT("\" clip ")+Args+TEXT(" --json")),
            &Code,&Out,&Error);
        Out+=Error;
        return Code;
    };
    auto Refused=[&](const FString& Args,const TCHAR* Why){
        FString Out;
        const int32 Code=Read(Args,Out);
        const bool Good=Code!=0 && (!*Why || Out.Contains(Why));
        if (!Good) UE_LOG(LogTemp,Display,TEXT("PW_REVIEW reader %s code=%d %s"),*Args,Code,*Out.Left(400));
        return Good;
    };
    auto Reads=[&](const FString& Args,FString& Out){
        const int32 Code=Read(Args,Out);
        if (Code) UE_LOG(LogTemp,Display,TEXT("PW_REVIEW reader %s code=%d %s"),*Args,Code,*Out.Left(400));
        return Code==0;
    };
    auto Bytes=[&](const FString& Path){
        TArray<uint8> Out;
        FFileHelper::LoadFileToArray(Out,*Path);
        return Out;
    };
    // Frames and data. The reservation slot in the first 56 bytes is rewritten by a check.
    auto Recorded=[&](const FString& Id){
        TArray<uint8> Out=Bytes(Root/Id/TEXT("journal.bin"));
        if (Out.Num()>56) Out.RemoveAt(0,56);
        Out.Append(Bytes(Root/Id/TEXT("blocks.bin")));
        return Out;
    };
    auto Names=[&](const FString& Id){
        TArray<FString> Out;
        Files.FindFiles(Out,*(Root/Id/TEXT("*")),true,true);
        Out.Sort();
        return FString::Join(Out,TEXT(","));
    };
    auto Hold=[&](const FString& Path,DWORD Share){
        return ::CreateFileW(*FPaths::ConvertRelativePathToFull(Path),GENERIC_READ|GENERIC_WRITE,Share,nullptr,
            OPEN_EXISTING,0,nullptr);
    };
    auto Settle=[&](FRecorder& R){
        const double End=FPlatformTime::Seconds()+20;
        do
        {
            R.Update();
            FPlatformProcess::Sleep(.01f);
        }
        while (FPlatformTime::Seconds()<End && (R.Interrupted()->Busy() || R.Interrupted()->Scanning() || R.Removing.Num()));
        return !R.Interrupted()->Busy() && !R.Interrupted()->Scanning() && !R.Removing.Num();
    };

    // Earlier trials leave journals of their own in this store. They are the baseline, and stay as they are.
    int32 Baseline=0;
    {
        FRecorder Earlier;
        Earlier.FindInterrupted();
        if (!Check(TEXT("baseline"),Settle(Earlier))) return false;
        Baseline=Earlier.Interrupted()->Items.Num();
    }

    FString Shared,Dropped,Held,Closing,Linked;
    const FString Foreign=TEXT("00000000000000f1");
    // Later panel checks count the clips of this store, and its quota scan refuses a link.
    ON_SCOPE_EXIT
    {
        if (!Linked.IsEmpty() && (::GetFileAttributesW(*FPaths::ConvertRelativePathToFull(Root/Linked))&
            FILE_ATTRIBUTE_REPARSE_POINT)) ::RemoveDirectoryW(*FPaths::ConvertRelativePathToFull(Root/Linked));
        for (const auto& Id:{Shared,Dropped,Held,Closing,Foreign})
            if (!Id.IsEmpty()) Files.DeleteDirectory(*(Root/Id),false,true);
        Files.DeleteDirectory(*(Store/TEXT("Outside")),false,true);
    };
    if (!Check(TEXT("fixtures"),Journal::Leave(Shared) && Journal::Leave(Dropped) && Journal::Leave(Held) &&
        Journal::Leave(Closing) && Journal::Leave(Linked))) return false;
    // A copy under another name, and a link to a folder which holds a real recording. Neither is listed.
    const FString Outside=Store/TEXT("Outside")/Linked;
    if (!Check(TEXT("foreign and linked fixtures"),Files.MakeDirectory(*(Root/Foreign),true) &&
        Files.Copy(*(Root/Foreign/TEXT("journal.bin")),*(Root/Dropped/TEXT("journal.bin")))==COPY_OK &&
        Files.MakeDirectory(*FPaths::GetPath(Outside),true) &&
        ::MoveFileW(*FPaths::ConvertRelativePathToFull(Root/Linked),*FPaths::ConvertRelativePathToFull(Outside)))) return false;
    auto Quoted=[](FString Path){
        Path=FPaths::ConvertRelativePathToFull(Path);
        FPaths::MakePlatformFilename(Path);
        return TEXT("\"")+Path+TEXT("\"");
    };
    {
        int32 Code=-1;
        FString Out,Error;
        FPlatformProcess::ExecProcess(TEXT("cmd.exe"),*(TEXT("/c mklink /J ")+Quoted(Root/Linked)+TEXT(" ")+Quoted(Outside)),
            &Code,&Out,&Error);
        if (!Check(TEXT("junction"),Code==0)) return false;
    }
    TMap<FString,TArray<uint8>> Seeds;
    for (const auto& Id:{Shared,Dropped,Held,Closing}) Seeds.Add(Id,Bytes(Root/Id/TEXT("journal.bin")));

    auto R=MakeUnique<FRecorder>();
    {
        // Another owner's lease, and a data file nobody else may open: discovery must read first frames only.
        const HANDLE Lease=Hold(Root/Held/TEXT("journal.bin"),FILE_SHARE_READ);
        const HANDLE Data=Hold(Root/Closing/TEXT("blocks.bin"),0);
        R->FindInterrupted();
        const bool Found=Settle(*R);
        ::CloseHandle(Lease);
        ::CloseHandle(Data);
        auto* State=R->Interrupted();
        UE_LOG(LogTemp,Display,TEXT("PW_REVIEW found=%d baseline=%d"),State->Items.Num(),Baseline);
        if (!Check(TEXT("startup finds the three new ones which nobody holds"),Found &&
            State->Items.Num()==Baseline+3 && State->Find(Shared) && State->Find(Dropped) && State->Find(Closing) &&
            !State->Find(Held))) return false;
        Check(TEXT("no library read and no grant"),R->Library.IsEmpty() && !Files.FileExists(*(Root/Shared/TEXT("shared.json"))));
        for (const auto& Seed:Seeds) Check(TEXT("discovery changes nothing"),Bytes(Root/Seed.Key/TEXT("journal.bin"))==Seed.Value);
    }
    auto* State=R->Interrupted();
    // The store's quota scan refuses any link in it, so the junction goes before anything is recovered.
    Check(TEXT("the copy under another name and the linked folder are not listed"),
        !State->Find(Foreign) && !State->Find(Linked) && Names(Foreign)==TEXT("journal.bin") &&
        Files.FileExists(*(Outside/TEXT("journal.bin"))) &&
        ::RemoveDirectoryW(*FPaths::ConvertRelativePathToFull(Root/Linked)));
    Check(TEXT("badge"),Badge(*R)==FString::Printf(TEXT("Check interrupted recordings (%d)"),Baseline+3));
    {
        // A project of the same name in another folder is another project.
        const std::atomic<bool> Go{false};
        const FString Here=Journal::ProjectIdentity();
        const FString Elsewhere=TEXT("x:\\elsewhere\\")+FPaths::GetCleanFilename(Here);
        const int32 There=Discover(Root,Elsewhere,Go).Num(),Mine=Discover(Root,Here,Go).Num();
        UE_LOG(LogTemp,Display,TEXT("PW_REVIEW same name elsewhere=%d here=%d listed=%d"),There,Mine,State->Items.Num());
        // The held one has lost its owner since the panel's scan.
        Check(TEXT("the same name elsewhere sees none"),Elsewhere!=Here && !There && Mine==State->Items.Num()+1);
    }
    Check(TEXT("no choice before a check"),!State->Act(Shared,EAction::Recover,R->LibraryRevision));
    const auto Before=Recorded(Shared);
    auto Inspect=[&](const FString& Id){ return State->Check(Id,R->LibraryRevision) && Settle(*R) && State->Find(Id); };
    if (!Check(TEXT("check"),Inspect(Shared))) return false;
    {
        const auto* Item=State->Find(Shared);
        Check(TEXT("recoverable, may be recovered or discarded"),Item->Checked && Item->Outcome.State==EState::Recoverable &&
            Item->Offers(EAction::Recover) && Item->Offers(EAction::Discard) && !Item->Offers(EAction::Finish) &&
            Item->Describe().Contains(TEXT("Verified through 2.2 s")));
        Check(TEXT("a check keeps the recording"),Recorded(Shared)==Before);
    }
    ++R->LibraryRevision;
    R->Update();
    Check(TEXT("a changed library needs a new check"),!State->Find(Shared)->Checked &&
        !State->Act(Shared,EAction::Recover,R->LibraryRevision) && State->Message.Contains(TEXT("Check it again")));
    if (!Check(TEXT("check again"),Inspect(Shared))) return false;
    Check(TEXT("a check which outlives its library says so"),State->Check(Shared,R->LibraryRevision++) && Settle(*R) &&
        !State->Find(Shared)->Checked && State->Message.Contains(TEXT("Check it again")));
    {
        // A scan which meets the worker's recording while it is held must not take it off the list.
        HANDLE Lease=Hold(Root/Shared/TEXT("journal.bin"),FILE_SHARE_READ);
        State->Rescan();
        R->Update();
        const bool Began=State->Check(Shared,R->LibraryRevision);
        const double End=FPlatformTime::Seconds()+10;
        while (!State->TrialScanned() && FPlatformTime::Seconds()<End) FPlatformProcess::Sleep(.005f);
        const std::atomic<bool> Go{false};
        const bool Hidden=!Discover(Root,Journal::ProjectIdentity(),Go).ContainsByPredicate(
            [&](const FFound& Item){return Item.Id==Shared;});
        ::CloseHandle(Lease);
        while (!State->TrialWorked() && FPlatformTime::Seconds()<End) FPlatformProcess::Sleep(.005f);
        const bool Both=State->TrialScanned() && State->TrialWorked();
        R->Update();
        Check(TEXT("an overlapped scan keeps the list"),Began && Hidden && Both && State->Find(Shared) &&
            State->Find(Shared)->Checked && Settle(*R) && State->Find(Shared) && State->Find(Shared)->Checked);
    }
    // The worker meets a busy store after publishing and finishes by its own retry.
    State->Prepare=[](FRequest& Q){ Q.Stop=TEXT("published"); };
    const uint32 Ran=State->Actions;
    Check(TEXT("recover"),State->Act(Shared,EAction::Recover,R->LibraryRevision) && Settle(*R));
    State->Prepare=nullptr;
    Check(TEXT("published once, privately"),!State->Find(Shared) && State->Actions==Ran+1 &&
        State->Message.Contains(TEXT("private clip")) && Names(Shared)==TEXT("blocks.bin,manifest.json"));
    R->LoadLibrary();
    {
        const auto* Clip=R->Library.FindByPredicate([&](const FReceipt& C){return C.Id==Shared;});
        if (!Check(TEXT("listed as a recovered private clip"),Clip && Clip->bRecovered && Clip->Access==EClipAccess::Private))
            return false;
    }

    const FString Markers=TEXT("read ")+Shared+TEXT(" --tracks markers --limit 1");
    FString Out,Cursor;
    Check(TEXT("denied before sharing"),Refused(Markers,TEXT("private")));
    FFileHelper::SaveStringToFile(TEXT("x"),*(Root/Shared/TEXT("stray.bin")));
    Check(TEXT("no grant beside another file"),!R->Share(Shared,true,TEXT(""),TEXT("diagnostics")));
    Files.Delete(*(Root/Shared/TEXT("stray.bin")));
    FFileHelper::SaveStringToFile(TEXT("x"),*(Root/Shared/TEXT("journal.bin")));
    Check(TEXT("no grant beside a journal"),!R->Share(Shared,true,TEXT(""),TEXT("diagnostics")));
    Files.Delete(*(Root/Shared/TEXT("journal.bin")));
    const auto Data=Bytes(Root/Shared/TEXT("blocks.bin"));
    {
        auto Short=Data;
        Short.Pop();
        FFileHelper::SaveArrayToFile(Short,*(Root/Shared/TEXT("blocks.bin")));
        Check(TEXT("no grant for short data"),!R->Share(Shared,true,TEXT(""),TEXT("diagnostics")));
        FFileHelper::SaveArrayToFile(Data,*(Root/Shared/TEXT("blocks.bin")));
    }
    Check(TEXT("share"),R->Share(Shared,true,TEXT(""),TEXT("diagnostics")));
    Check(TEXT("read"),Reads(Markers,Out) && Out.Contains(TEXT("bookmark")));
    {
        FData Reply;
        Check(TEXT("a cursor for the second row"),ReadJson(Out.TrimStartAndEnd(),Reply) && !(Cursor=Field(Reply,TEXT("next"))).IsEmpty());
    }
    Check(TEXT("cursor works"),Reads(Markers+TEXT(" --cursor ")+Cursor,Out));
    Check(TEXT("withdraw"),R->Share(Shared,false,TEXT(""),TEXT("")));
    Check(TEXT("denied after withdrawal"),Refused(Markers,TEXT("private")) &&
        Refused(Markers+TEXT(" --cursor ")+Cursor,TEXT("private")));
    Check(TEXT("share again"),R->Share(Shared,true,TEXT(""),TEXT("diagnostics")) && Reads(Markers,Out));
    Check(TEXT("the old cursor has expired"),Refused(Markers+TEXT(" --cursor ")+Cursor,TEXT("expired")));
    Check(TEXT("share without markers"),R->Share(Shared,true,TEXT(""),TEXT("markers,diagnostics")));
    Check(TEXT("exclusions hold"),Refused(Markers,TEXT("unavailable")));
    R->RemoveClips({Shared});
    Check(TEXT("remove"),Settle(*R) && !Files.DirectoryExists(*(Root/Shared)));
    State->Rescan();
    Check(TEXT("nothing returns after removal"),Settle(*R) && !State->Find(Shared) &&
        !FRecorder::ReadLibrary().ContainsByPredicate([&](const FReceipt& C){return C.Id==Shared;}) &&
        Refused(TEXT("show ")+Shared,TEXT("")));

    if (!Check(TEXT("check the one to discard"),Inspect(Dropped))) return false;
    const auto Kept=R->Library.Num();
    {
        // A file which appears before the journal goes stops a Discard whose data has gone already.
        const FString Stray=Root/Dropped/TEXT("stray.bin");
        State->Prepare=[&](FRequest& Q){
            Q.BeforeCheck=[&](const TCHAR* Phase){
                if (!FCString::Strcmp(Phase,TEXT("retire"))) FFileHelper::SaveStringToFile(TEXT("x"),*Stray);
            };
        };
        Check(TEXT("a stopped discard claims nothing"),State->Act(Dropped,EAction::Discard,R->LibraryRevision) &&
            Settle(*R) && Names(Dropped)==TEXT("journal.bin,stray.bin") && State->Find(Dropped) &&
            !State->Find(Dropped)->Checked && State->Message.Contains(TEXT("Check it again")) &&
            !State->Message.Contains(TEXT("removed")) && !State->Message.Contains(TEXT("Nothing")));
        State->Prepare=nullptr;
        Files.Delete(*Stray);
        if (!Check(TEXT("the rest can be checked"),Inspect(Dropped) &&
            State->Find(Dropped)->Outcome.State==EState::DiscardOnly)) return false;
    }
    Check(TEXT("discard"),State->Act(Dropped,EAction::Discard,R->LibraryRevision) && Settle(*R) && !State->Find(Dropped) &&
        State->Message.Contains(TEXT("Discarded")) && Names(Dropped).IsEmpty() && R->Library.Num()==Kept);

    // The lease which hid this one has ended.
    Check(TEXT("found once its owner has gone"),State->Find(Held)!=nullptr);
    {
        const HANDLE Lease=Hold(Root/Held/TEXT("journal.bin"),FILE_SHARE_READ);
        Check(TEXT("a check of a held recording says busy"),Inspect(Held) && !State->Find(Held)->Checked &&
            State->Find(Held)->Outcome.Status==Result::Busy && State->Message.Contains(TEXT("using these files")));
        ::CloseHandle(Lease);
        // Cut its data below the first checkpoint.
        auto Cut=Bytes(Root/Held/TEXT("blocks.bin"));
        Cut.SetNum(8);
        FFileHelper::SaveArrayToFile(Cut,*(Root/Held/TEXT("blocks.bin")));
        Check(TEXT("unproven data may only be discarded"),Inspect(Held) && State->Find(Held)->Checked &&
            State->Find(Held)->Outcome.State==EState::Unproven && State->Find(Held)->Offers(EAction::Discard) &&
            !State->Find(Held)->Offers(EAction::Recover) && !State->Find(Held)->Offers(EAction::Finish) &&
            State->Find(Held)->Describe().Contains(TEXT("could not be verified")) &&
            State->Act(Held,EAction::Discard,R->LibraryRevision) && Settle(*R) && !State->Find(Held) && Names(Held).IsEmpty());
    }

    if (!Check(TEXT("check the one to close on"),Inspect(Closing))) return false;
    const auto Seed=Recorded(Closing);
    std::atomic<bool> Entered{false},Release{false};
    State->Prepare=[&](FRequest& Q){
        Q.BeforeCheck=[&](const TCHAR* Phase){
            if (FCString::Strcmp(Phase,TEXT("move"))) return;
            Entered=true;
            while (!Release) FPlatformProcess::Sleep(.005f);
        };
    };
    Check(TEXT("start recovery"),State->Act(Closing,EAction::Recover,R->LibraryRevision));
    for (double End=FPlatformTime::Seconds()+5; !Entered && FPlatformTime::Seconds()<End;) FPlatformProcess::Sleep(.005f);
    State->CancelWork();
    Release=true;
    const double Start=FPlatformTime::Seconds();
    R->Shutdown();
    const double Took=FPlatformTime::Seconds()-Start;
    UE_LOG(LogTemp,Display,TEXT("PW_REVIEW close entered=%d seconds=%.3f files=%s"),int32(Entered),Took,*Names(Closing));
    Check(TEXT("closing cancels and keeps the recording"),Entered && Took<3 && Recorded(Closing)==Seed &&
        !Files.FileExists(*(Root/Closing/TEXT("manifest.json"))));
    Check(TEXT("nothing starts after closing"),!State->Check(Closing,R->LibraryRevision));

    auto Next=MakeUnique<FRecorder>();
    Next->FindInterrupted();
    Check(TEXT("the next start lists it"),Settle(*Next) && Next->Interrupted()->Find(Closing));
    State=Next->Interrupted();
    Check(TEXT("and continues it"),State->Check(Closing,Next->LibraryRevision) && Settle(*Next) &&
        State->Act(Closing,EAction::Recover,Next->LibraryRevision) && Settle(*Next) && !State->Find(Closing) &&
        Names(Closing)==TEXT("blocks.bin,manifest.json"));
    Check(TEXT("the copy under another name was left alone"),
        Names(Foreign)==TEXT("journal.bin") && !State->Find(Foreign));
    Next->Shutdown();

    UE_LOG(LogTemp,Display,TEXT("PW_REVIEW steps=%d errors=%d"),Step,Test.HasAnyErrors()?1:0);
    return true;
}
