// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included inside FPawnWireBridgeModule. Only a dedicated child accepts suite control.
bool SuiteChild=false;
bool SuiteClosing=false;
FString SuiteOwner;
FString SuiteLevel;

void InitSuite()
{
    SuiteChild=FParse::Param(FCommandLine::Get(),TEXT("PawnWireSuite"));
    if (!SuiteChild || !GIsEditor || !FApp::IsUnattended() ||
        FParse::Param(FCommandLine::Get(),TEXT("PawnWireSetup")) ||
        FParse::Param(FCommandLine::Get(),TEXT("PawnWireScreenshots"))) return;
    const FString Value=FPlatformMisc::GetEnvironmentVariable(TEXT("PAWNWIRE_SUITE_OWNER"));
    FPlatformMisc::SetEnvironmentVar(TEXT("PAWNWIRE_SUITE_OWNER"),TEXT(""));
    FGuid Nonce;
    if (Value.Len()==32 && FGuid::ParseExact(Value,EGuidFormats::Digits,Nonce) && Nonce.IsValid())
        SuiteOwner=Value;
}

static FString SuitePackage(const UWorld* Current)
{
    if (!Current) return {};
    const UPackage* Package=Current->GetOutermost();
    FString Path=Package->GetName();
    if (Current->WorldType==EWorldType::PIE)
    {
        const FString Prefix=FString::Printf(TEXT("UEDPIE_%d_"),Package->GetPIEInstanceID());
        int32 Slash;
        if (!Path.FindLastChar(TEXT('/'),Slash) ||
            !Path.Mid(Slash+1).StartsWith(Prefix,ESearchCase::CaseSensitive)) return {};
        Path.RemoveAt(Slash+1,Prefix.Len());
    }
    return Path;
}

bool SuiteIdle() const
{
    return GEditor && !GEditor->PlayWorld && !GEditor->IsPlaySessionInProgress() &&
        !bPlayAsked && !Preparing && !InPlay && !Run.Active && !Batch.Result && !Peers.Active &&
        !PendingCollect && !PeerCollect && !AwaitingCapture && !Menu.IsSet();
}

FObject SuiteCommand(const FString& Op)
{
    if (!SuiteChild || !bDrive || !GEditor || SuiteOwner.IsEmpty()) return Status(TEXT("denied"));
    if (Op==TEXT("suite_close"))
    {
        if (!SuiteIdle()) return Status(TEXT("busy"));
        SuiteClosing=true;
        return Status(TEXT("closing"));
    }
    auto R=Status(TEXT("ok"));
    if (SuiteLevel.IsEmpty() && SuiteIdle()) SuiteLevel=SuitePackage(GEditor->GetEditorWorldContext().World());
    R->SetStringField(TEXT("project_file"),FPaths::ConvertRelativePathToFull(FPaths::GetProjectFilePath()));
    R->SetStringField(TEXT("package"),SuitePackage(GEditor->GetEditorWorldContext().World()));
    R->SetStringField(TEXT("play_package"),SuitePackage(GEditor->PlayWorld));
    R->SetBoolField(TEXT("idle"),SuiteIdle());
    return R;
}
