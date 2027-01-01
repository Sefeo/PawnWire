// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Opens the store which tests/interruption_trial.py left after its kills, through the same review state as the panel,
// and makes the one choice which each recording offers. The script compares the result with its own witnesses.
IMPLEMENT_SIMPLE_AUTOMATION_TEST(FKilledStoreTest,"PawnWire.TestHost.KilledStore",
    EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)
bool FKilledStoreTest::RunTest(const FString&)
{
    using namespace Recovery;
    FString Store;
    const FString Own=FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA"));
    if (!OwnClips() || !FParse::Value(FCommandLine::Get(),TEXT("PawnWireKilledStore="),Store)) return false;
    FPaths::NormalizeDirectoryName(Store);
    FString Beside=Own;
    FPaths::NormalizeDirectoryName(Beside);
    if (!FPaths::IsSamePath(FPaths::GetPath(Store),FPaths::GetPath(Beside)) ||
        !FPaths::GetCleanFilename(Store).StartsWith(TEXT("Interrupt-")))
    {
        AddError(TEXT("not a store of the interruption trial"));
        return false;
    }
    ON_SCOPE_EXIT { FPlatformMisc::SetEnvironmentVar(TEXT("LOCALAPPDATA"),*Own); };
    auto Settle=[](FRecorder& R){
        const double End=FPlatformTime::Seconds()+20;
        do
        {
            R.Update();
            FPlatformProcess::Sleep(.01f);
        }
        while (FPlatformTime::Seconds()<End && (R.Interrupted()->Busy() || R.Interrupted()->Scanning()));
        return !R.Interrupted()->Busy() && !R.Interrupted()->Scanning();
    };
    for (const TCHAR* Part:{TEXT(""),TEXT("Torn")})
    {
        FPlatformMisc::SetEnvironmentVar(TEXT("LOCALAPPDATA"),*(Store/Part));
        const FString Name=*Part ? Part : TEXT("Killed");
        auto R=MakeUnique<FRecorder>();
        R->FindInterrupted();
        if (!TestTrue(TEXT("the scan ends"),Settle(*R))) return false;
        auto* State=R->Interrupted();
        TArray<FString> Ids;
        for (const auto& Item:State->Items) Ids.Add(Item.Id);
        UE_LOG(LogTemp,Display,TEXT("PW_KILLED %s found %s"),*Name,*FString::Join(Ids,TEXT(",")));
        for (const auto& Id:Ids)
        {
            if (!TestTrue(TEXT("check ")+Id,State->Check(Id,R->LibraryRevision) && Settle(*R) && State->Find(Id) &&
                State->Find(Id)->Checked)) continue;
            const auto& Item=*State->Find(Id);
            const EAction Action=Item.Offers(EAction::Recover) ? EAction::Recover : EAction::Finish;
            UE_LOG(LogTemp,Display,TEXT("PW_KILLED %s check %s state=%d press=%d through=%lld action=%s"),*Name,*Id,
                int32(Item.Outcome.State),int32(Item.Outcome.Press),Item.Outcome.Through,
                Action==EAction::Recover ? TEXT("recover") : TEXT("finish"));
            TestTrue(TEXT("act ")+Id,Item.Offers(Action) && State->Act(Id,Action,R->LibraryRevision) && Settle(*R) &&
                !State->Find(Id));
            if (!State->Message.IsEmpty()) UE_LOG(LogTemp,Display,TEXT("PW_KILLED %s said %s"),*Name,*State->Message);
        }
        State->Rescan();
        TestTrue(TEXT("nothing is left to recover"),Settle(*R) && State->Items.IsEmpty());
        R->LoadLibrary();
        for (const auto& Id:Ids)
        {
            const auto* Clip=R->Library.FindByPredicate([&](const FReceipt& C){return C.Id==Id;});
            TestTrue(TEXT("listed as private ")+Id,Clip && Clip->Access==EClipAccess::Private);
        }
        R->Shutdown();
    }
    return !HasAnyErrors();
}
