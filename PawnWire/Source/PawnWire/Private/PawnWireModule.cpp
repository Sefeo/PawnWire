// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireObservation.h"
#include "Misc/CoreDelegates.h"
#include "Interfaces/IPluginManager.h"
#include "Misc/ConfigCacheIni.h"
#include "HAL/FileManager.h"
#include "Misc/Paths.h"
#include "WireVersions.h"

using namespace PawnWire;

FString PawnWire::PluginVersion()
{
    const auto Plugin=IPluginManager::Get().FindPlugin(TEXT("PawnWire"));
    return Plugin ? Plugin->GetDescriptor().VersionName : FString();
}

FString PawnWire::InstalledCli()
{
    const auto Plugin=IPluginManager::Get().FindPlugin(TEXT("PawnWire"));
    if(!Plugin) return {};
    const FString Cli=FPaths::ConvertRelativePathToFull(Plugin->GetBaseDir()/TEXT("CLI/pw"));
    if(!IFileManager::Get().FileExists(*(Cli+TEXT(".cmd")))) return {};
    return CliCommand(Cli,FPaths::ConvertRelativePathToFull(FPaths::ProjectDir()));
}

FString PawnWire::CliCommand(FString Cli,const FString& Project)
{
    const bool bInside=Cli.StartsWith(Project);
    if(bInside) Cli=TEXT("./")+Cli.RightChop(Project.Len());
    // PowerShell also ends a quoted text at each of the four curly single quotes, U+2018 to U+201B.
    FString Quoted; bool bPlain=bInside;
    for(const TCHAR C:Cli)
    {
        bPlain&=FChar::IsAlnum(C) || FCString::Strchr(TEXT("./_-"),C);
        if(C==TEXT('\'') || (C>=0x2018 && C<=0x201B)) Quoted+=C;
        Quoted+=C;
    }
    // In a full path, or one that holds [ ], PowerShell takes the file `pw` for Git Bash, unless the name is complete.
    return bPlain ? Cli : TEXT("& '")+Quoted+TEXT(".cmd'");
}

class FPawnWireModule final : public IModuleInterface
{
    FDelegateHandle ExitHandle;

    // Both uses the recorder's observation sink. Stop its producer first,
    // independently of multicast order and without loading a feature at exit.
    void StopFeatures()
    {
        if (auto* B=FModuleManager::GetModulePtr<IBridgeModule>(TEXT("PawnWireBridge"))) B->StopBeforeExit();
        if (auto* R=FModuleManager::GetModulePtr<IRecorderModule>(TEXT("PawnWireRecorder"))) R->StopBeforeExit();
    }

    void ShutdownModule() override
    {
        FCoreDelegates::OnEnginePreExit.Remove(ExitHandle);
    }

    void StartupModule() override
    {
        if(IsRunningCommandlet()) return;
        const auto& Modules=IPluginManager::Get().FindPlugin(TEXT("PawnWire"))->GetDescriptor().Modules;
        auto Has=[&](FName Name){ return Modules.ContainsByPredicate([&](const auto& M){return M.Name==Name;}); };
        const bool HasRecorder=Has(TEXT("PawnWireRecorder"));
        const bool HasBridge=Has(TEXT("PawnWireBridge"));
        const FString Installed=HasRecorder && HasBridge ? TEXT("Both") : HasRecorder ? TEXT("Recorder") : TEXT("Bridge");
        FString Mode;
        if(!FParse::Value(FCommandLine::Get(),TEXT("PawnWireMode="),Mode) &&
           !GConfig->GetString(TEXT("PawnWire"),TEXT("Mode"),Mode,GEditorPerProjectIni)) Mode=Installed;
        const bool Record=Mode==TEXT("Both") || Mode==TEXT("Recorder");
        const bool Bridge=Mode==TEXT("Both") || Mode==TEXT("Bridge");
        if((!Record && !Bridge) || (Record && !HasRecorder) || (Bridge && !HasBridge))
        {
            UE_LOG(LogTemp,Error,TEXT("PawnWire: incompatible mode %s for %s, features disabled"),*Mode,*Installed);
            return;
        }
        // Load both before enabling either. A partial install must never open the endpoint.
        auto& Manager=FModuleManager::Get();
        auto* R=Record ? Manager.LoadModulePtr<IRecorderModule>(TEXT("PawnWireRecorder")) : nullptr;
        auto* B=Bridge ? Manager.LoadModulePtr<IBridgeModule>(TEXT("PawnWireBridge")) : nullptr;
        if((Record && !R) || (Bridge && !B))
        {
            UE_LOG(LogTemp,Error,TEXT("PawnWire: missing feature module, features disabled"));
            return;
        }
        ExitHandle=FCoreDelegates::OnEnginePreExit.AddRaw(this,&FPawnWireModule::StopFeatures);
        auto* Sink=R ? &R->Initialize(Bridge) : nullptr;
        if(B) B->Initialize(Sink);
        UE_LOG(LogTemp,Display,TEXT("PawnWire: installed=%s mode=%s recorder=%d bridge=%d history=%d keys=%d"),
            *Installed,*Mode,Record,Bridge,Sink && Sink->Enabled(),Sink && Sink->bKeys);
    }
};
IMPLEMENT_MODULE(FPawnWireModule,PawnWire)
