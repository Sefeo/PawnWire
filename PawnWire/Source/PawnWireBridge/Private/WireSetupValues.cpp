// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireSetupValues.h"
#include "Traversal.h"
#include "StatePath.h"
#include "EdGraph/EdGraph.h"
#include "Engine/Blueprint.h"
#include "Engine/BlueprintGeneratedClass.h"
#include "K2Node_CustomEvent.h"
#include "K2Node_Event.h"
#include "Engine/Level.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/Controller.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/GameStateBase.h"
#include "GameFramework/PlayerState.h"
#include "GameFramework/WorldSettings.h"
#include "Camera/PlayerCameraManager.h"
#include "GameFramework/HUD.h"
#include "Interfaces/IPluginManager.h"
#include "Interfaces/IProjectManager.h"
#include "ProjectDescriptor.h"
#include "Misc/PackageName.h"
#include "UObject/UnrealType.h"
#include "UObject/StructOnScope.h"

namespace PawnWire
{
namespace
{
bool RuntimeModule(const TArray<FModuleDescriptor>& Modules,const FString& Package)
{
    for (const auto& M:Modules)
        if ((M.Type==EHostType::Runtime || M.Type==EHostType::RuntimeNoCommandlet) &&
            Package==TEXT("/Script/")+M.Name.ToString()) return true;
    return false;
}

bool GameDeclaration(UClass* Class)
{
    const FString Package=Class->GetOutermost()->GetName();
    const bool Native=Class->HasAnyClassFlags(CLASS_Native);
    if (!Native && !Cast<UBlueprintGeneratedClass>(Class)) return false;
    const FString Root=FPackageName::GetPackageMountPoint(Package,false).ToString();
    const auto* Project=IProjectManager::Get().GetCurrentProject();
    if (!Project) return false;
    if (Native ? RuntimeModule(Project->Modules,Package) : Root==TEXT("/Game/")) return true;
    for (const auto& Plugin:IPluginManager::Get().GetEnabledPlugins())
    {
        if (Plugin->GetLoadedFrom()!=EPluginLoadedFrom::Project || Plugin->GetName()==TEXT("PawnWire")) continue;
        if (Native)
        {
            if (RuntimeModule(Plugin->GetDescriptor().Modules,Package)) return true;
        }
        else if (Plugin->CanContainContent() && Root==Plugin->GetMountedAssetPath() &&
                 (Plugin->GetDescriptor().Modules.IsEmpty() ||
                  Plugin->GetDescriptor().Modules.ContainsByPredicate([](const FModuleDescriptor& M)
                  { return M.Type==EHostType::Runtime || M.Type==EHostType::RuntimeNoCommandlet; }))) return true;
    }
    return false;
}

bool Infrastructure(UObject* O)
{
    if (O->IsA<AController>() || O->IsA<AWorldSettings>() || O->IsA<AGameModeBase>() ||
        O->IsA<AGameStateBase>() || O->IsA<APlayerState>() || O->IsA<APlayerCameraManager>() ||
        O->IsA<AHUD>() || O->IsTemplate() || O->IsEditorOnly() || O->IsAsset() ||
        O->GetClass()->HasAnyClassFlags(CLASS_Deprecated|CLASS_NewerVersionExists)) return true;
    for (UClass* C=O->GetClass(); C; C=C->GetSuperClass())
        if (C->GetOutermost()->GetName()==TEXT("/Script/GameplayAbilities")) return true;
    return false;
}

bool Refuse(FString* Reason,const TCHAR* Code)
{
    if (Reason) *Reason=Code;
    return false;
}

bool Writable(FProperty* P,UClass* Decl,FString* Reason)
{
    if (!P || !Decl || P->ArrayDim!=1 || !P->HasAnyPropertyFlags(CPF_BlueprintVisible) ||
        P->HasAnyPropertyFlags(CPF_Config|CPF_GlobalConfig|CPF_EditorOnly|CPF_Deprecated|CPF_RepNotify) ||
        !P->RepNotifyFunc.IsNone() || P->HasSetterOrGetter() || P->HasMetaData(TEXT("BlueprintGetter")) || P->HasMetaData(TEXT("BlueprintSetter")) ||
        P->HasMetaData(TEXT("FieldNotify")) ||
        P->HasMetaData(TEXT("PasswordField")) || PrivateName(P->GetName()) ||
        PrivateName(Decl->GetAuthoredNameForField(P))) return false;
    if (P->GetBoolMetaData(TEXT("BlueprintPrivate")) ||
        P->HasAnyPropertyFlags(CPF_Protected|CPF_NativeAccessSpecifierProtected|CPF_NativeAccessSpecifierPrivate))
        return Refuse(Reason,TEXT("protected"));
    if (P->HasAnyPropertyFlags(CPF_BlueprintReadOnly|CPF_EditConst)) return Refuse(Reason,TEXT("read_only"));
    if (Decl==UCharacterMovementComponent::StaticClass() && P->GetName()==TEXT("MaxWalkSpeed")) return true;
    if (auto* BP=Cast<UBlueprintGeneratedClass>(Decl))
    {
        if (BP->FieldNotifies.Contains(FFieldNotificationId(P->GetFName()))) return false;
    }
    else if (!P->HasAnyPropertyFlags(CPF_NativeAccessSpecifierPublic)) return false;
    return GameDeclaration(Decl);
}

bool Convert(FProperty* P,const TSharedPtr<FJsonValue>& V,double& Out,FString* Reason=nullptr)
{
    if (CastField<FBoolProperty>(P))
    {
        if (V->Type!=EJson::Boolean) return Refuse(Reason,TEXT("type"));
        Out=V->AsBool() ? 1 : 0;
        return true;
    }
    auto* N=CastField<FNumericProperty>(P);
    if (!N || N->GetIntPropertyEnum() || V->Type!=EJson::Number) return Refuse(Reason,TEXT("type"));
    const double X=V->AsNumber();
    if (!FMath::IsFinite(X)) return Refuse(Reason,TEXT("range"));
    Out=X;
    if (N->IsInteger())
    {
        if (FMath::Abs(X)>=9007199254740992. || X!=double(int64(X)) || !N->CanHoldValue(int64(X)))
            return Refuse(Reason,TEXT("range"));
    }
    else if (CastField<FFloatProperty>(P))
    {
        if (FMath::Abs(X)>MAX_flt) return Refuse(Reason,TEXT("range"));
        Out=double(float(X));
        if (FMath::Abs(Out-X)>FMath::Abs(X)*1.e-7) return Refuse(Reason,TEXT("range"));
    }
    else if (!CastField<FDoubleProperty>(P)) return false;
    if (P->GetOwnerClass()==UCharacterMovementComponent::StaticClass() && X<0) return Refuse(Reason,TEXT("range"));
    for (const TCHAR* Key:{TEXT("ClampMin"),TEXT("ClampMax"),TEXT("UIMin"),TEXT("UIMax")})
    {
        if (!P->HasMetaData(Key)) continue;
        const FString Limit=P->GetMetaData(Key);
        // Blueprint numeric properties can serialize all four keys with no
        // bounds. Match the editor's NumericPropertyParams empty-string rule.
        if (Limit.IsEmpty()) continue;
        double Bound=0;
        if (!Limit.IsNumeric() || !LexTryParseString(Bound,*Limit) || !FMath::IsFinite(Bound)) return false;
        if (FString(Key).EndsWith(TEXT("Min")) ? X<Bound || Out<Bound : X>Bound || Out>Bound)
            return Refuse(Reason,TEXT("range"));
    }
    return true;
}

void Store(FProperty* P,void* Data,double Storage)
{
    if (auto* B=CastField<FBoolProperty>(P)) B->SetPropertyValue(Data,Storage!=0);
    else
    {
        auto* N=CastFieldChecked<FNumericProperty>(P);
        if (N->IsInteger()) N->SetIntPropertyValue(Data,uint64(int64(Storage)));
        else N->SetFloatingPointPropertyValue(Data,Storage);
    }
}

// JSON lookups can fold case. Match the declared spelling before admitting
// a batch, including inputs to an override.
TSharedPtr<FJsonValue> ExactInput(const FObject& Inputs,const FString& Name)
{
    for (const auto& Pair:Inputs->Values)
        if (FStringView(Pair.Key).Equals(Name,ESearchCase::CaseSensitive)) return Pair.Value;
    return nullptr;
}

// Kismet's event stub can omit the access bits, or inherit them from a
// parent. The editor edits the custom event node's own FunctionFlags.
bool PublicAction(UFunction* Fn,UClass* Decl,FString* Reason)
{
    if (Fn->HasAnyFunctionFlags(FUNC_Private|FUNC_Protected)) return Refuse(Reason,TEXT("protected"));
    const bool Public=Fn->HasAnyFunctionFlags(FUNC_Public);
    if (Fn->HasAnyFunctionFlags(FUNC_Native) || !Cast<UBlueprintGeneratedClass>(Decl)) return Public;
    const auto* BP=Cast<UBlueprint>(Decl->ClassGeneratedBy.Get());
    if (!IsValid(BP) || BP->GeneratedClass!=Decl || !BP->IsUpToDate()) return false;

    const UK2Node_Event* Match=nullptr;
    TArray<UEdGraph*> Graphs;
    for (UEdGraph* Graph:BP->UbergraphPages)
    {
        if (!IsValid(Graph) || Graph->GetOuter()!=BP) return false;
        Graphs.Add(Graph);
        Graph->GetAllChildrenGraphs(Graphs);
    }
    for (UEdGraph* Graph:Graphs)
    {
        if (!IsValid(Graph)) return false;
        for (UEdGraphNode* Node:Graph->Nodes)
        {
            const auto* Event=Cast<UK2Node_Event>(Node);
            if (!Event) continue;
            if (!IsValid(Event)) return false;
            if (Event->GetFunctionName()!=Fn->GetFName()) continue;
            if (Match || Graph->GetOuter()!=BP || Event->GetOuter()!=Graph || Event->bInternalEvent ||
                !Event->IsNodeEnabled() || (Event->FunctionFlags & FUNC_NetFuncFlags)) return false;
            Match=Event;
        }
    }
    if (!Match)
    {
        // An override stub may inherit public access even after its event node disappears.
        // A Blueprint function has its own declaration in a separate function graph.
        if (!Public || Fn->HasAnyFunctionFlags(FUNC_Event)) return false;
        int32 Matches=0;
        for (const UEdGraph* Graph:BP->FunctionGraphs)
            if (IsValid(Graph) && Graph->GetOuter()==BP && Graph->GetFName()==Fn->GetFName()) ++Matches;
        return Matches==1;
    }
    if (Match->FunctionFlags & (FUNC_Private|FUNC_Protected)) return Refuse(Reason,TEXT("protected"));
    const auto* Custom=Cast<UK2Node_CustomEvent>(Match);
    if (!Custom) return Public;
    if (Custom->GetClass()!=UK2Node_CustomEvent::StaticClass() || Custom->bCallInEditor || Custom->bIsDeprecated ||
        (Custom->FunctionFlags & FUNC_AccessSpecifiers)!=FUNC_Public) return false;
    return Public || (Fn->HasAllFunctionFlags(FUNC_BlueprintCallable|FUNC_BlueprintEvent) &&
        !Fn->Script.IsEmpty() && !Match->bOverrideFunction &&
        Match->CustomFunctionName.ToString().Equals(Fn->GetName(),ESearchCase::CaseSensitive));
}

bool AllowedSignature(UFunction* Fn,const FObject& Inputs,FString* Reason)
{
    auto* Decl=Fn->GetOuterUClass();
    if (!Decl || !GameDeclaration(Decl) || !PublicAction(Fn,Decl,Reason) ||
        Fn->HasAnyFunctionFlags(FUNC_NetFuncFlags|FUNC_Exec|FUNC_Static|FUNC_EditorOnly|
            FUNC_Delegate|FUNC_MulticastDelegate|FUNC_HasOutParms|FUNC_UbergraphFunction)) return false;
    for (const TCHAR* Key:{TEXT("Latent"),TEXT("LatentInfo"),TEXT("WorldContext"),TEXT("DefaultToSelf"),
        TEXT("HidePin"),TEXT("InternalUseParam"),TEXT("BlueprintInternalUseOnly"),TEXT("BlueprintProtected"),
        TEXT("DeprecatedFunction"),TEXT("CallInEditor"),TEXT("CustomThunk")})
        if (Fn->HasMetaData(Key)) return false;
    if (Fn->NumParms!=Inputs->Values.Num()) return Refuse(Reason,TEXT("type"));
    int32 Count=0;
    for (TFieldIterator<FProperty> It(Fn,EFieldIteratorFlags::ExcludeSuper);It;++It)
    {
        auto* P=*It;
        if (!P->HasAnyPropertyFlags(CPF_Parm)) continue;
        const auto Name=P->GetName();
        const auto V=ExactInput(Inputs,Name);
        double Number=0;
        if (P->ArrayDim!=1 || P->HasAnyPropertyFlags(CPF_OutParm|CPF_ReferenceParm|CPF_ReturnParm|
            CPF_EditorOnly|CPF_Deprecated) || P->HasMetaData(TEXT("Hidden")) ||
            PrivateName(Name)) return false;
        if (!V) return Refuse(Reason,TEXT("type"));
        if (!Convert(P,V,Number,Reason)) return false;
        ++Count;
    }
    return Count==Fn->NumParms;
}

bool Read(FProperty* P,UObject* O,double& Out)
{
    const void* Data=P->ContainerPtrToValuePtr<void>(O);
    if (auto* B=CastField<FBoolProperty>(P)) Out=B->GetPropertyValue(Data) ? 1 : 0;
    else
    {
        auto* N=CastFieldChecked<FNumericProperty>(P);
        if (N->IsFloatingPoint()) Out=N->GetFloatingPointPropertyValue(Data);
        else
        {
            Out=N->CanHoldValue(int64(-1)) ? double(N->GetSignedIntPropertyValue(Data)) :
                double(N->GetUnsignedIntPropertyValue(Data));
            if (FMath::Abs(Out)>=9007199254740992.) return false;
        }
    }
    return FMath::IsFinite(Out);
}
}

bool FSetupSubject::Resolve(const FString& Handle,UWorld* W,APawn* Pawn,const FLiveReads& Reads)
{
    if (!Pawn) return false;
    World=W; Body=Pawn; BodyClass=Pawn->GetClass();
    Actor=Handle==TEXT("pawn") ? Pawn : Reads.Resolve(Handle);
    if (!Actor.IsValid()) return false;
    ActorClass=Actor->GetClass();
    return Live(W,Pawn);
}

bool FSetupSubject::Live(UWorld* W,APawn* Pawn) const
{
    auto* A=Actor.Get();
    return W && World.Get()==W && Pawn && Pawn->GetWorld()==W && !Pawn->IsActorBeingDestroyed() &&
        Body.Get()==Pawn && BodyClass.Get()==Pawn->GetClass() && A && !A->IsActorBeingDestroyed() &&
        A->GetWorld()==W && A->HasActorBegunPlay() && A->GetLevel() && A->GetLevel()->bIsVisible &&
        A->GetClass()==ActorClass.Get() && !Infrastructure(A);
}

bool FSetupAction::Bind(const FObject& Args,UWorld* W,APawn* Pawn,const FLiveReads& Reads,FString& Reason)
{
    Reason=TEXT("policy");
    Subject=Field(Args,TEXT("subject"));
    Action=Field(Args,TEXT("action"));
    const FObject* Named=nullptr;
    if (Args->Values.Num()!=3 || !Args->HasTypedField<EJson::String>(TEXT("subject")) ||
        !Args->HasTypedField<EJson::String>(TEXT("action")) || !Args->TryGetObjectField(TEXT("inputs"),Named) ||
        !Named || !*Named || (*Named)->Values.Num()>8 || Action.Len()<=12 || Action.Len()>128 ||
        !Action.StartsWith(TEXT("PawnWireLab_"),ESearchCase::CaseSensitive) ||
        PrivateName(Action) || !Resolve(Subject,W,Pawn,Reads)) return false;
    for (TCHAR C:Action)
        if (!FChar::IsAlnum(C) && C!=TEXT('_')) return false;
    Inputs=*Named;
    Function=Actor->FindFunction(FName(*Action,FNAME_Find));
    if (!Function.IsValid()) return Refuse(&Reason,TEXT("not_found"));
    Owner=Function->GetOuterUClass();
    if (!Owner.IsValid()) return false;
    Revision=ActorClass->FieldPathSerialNumber;
    OwnerRevision=Owner->FieldPathSerialNumber;
    return Check(W,Pawn,&Reason)!=nullptr;
}

UFunction* FSetupAction::Check(UWorld* W,APawn* Pawn,FString* Reason) const
{
    if (!Live(W,Pawn) || !Function.IsValid() || !Owner.IsValid() ||
        Revision!=ActorClass->FieldPathSerialNumber || OwnerRevision!=Owner->FieldPathSerialNumber) return nullptr;
    auto* Fn=Actor->FindFunction(Function->GetFName());
    if (Fn!=Function.Get() || !Fn->GetName().Equals(Action,ESearchCase::CaseSensitive) ||
        Fn->GetOuterUClass()!=Owner.Get() || !Actor->IsA(Owner.Get()) ||
        (!Fn->HasAnyFunctionFlags(FUNC_Native) && Fn->Script.IsEmpty())) return nullptr;
    // An inherited thunk may dispatch virtually. Check the concrete class
    // and every intervening class, plus the declarations it overrides.
    for (UClass* C=ActorClass.Get();C && C!=Owner.Get();C=C->GetSuperClass())
        if (!GameDeclaration(C)) return nullptr;
    for (auto* F=Fn;F;F=F->GetSuperFunction())
        if (!AllowedSignature(F,Inputs,Reason) || (F!=Fn && !Fn->IsSignatureCompatibleWith(F))) return nullptr;
    return Fn;
}

void FSetupAction::Dispatch(UFunction* Fn) const
{
    FStructOnScope Frame(Fn);
    for (TFieldIterator<FProperty> It(Fn,EFieldIteratorFlags::ExcludeSuper);It;++It)
    {
        auto* P=*It;
        if (!P->HasAnyPropertyFlags(CPF_Parm)) continue;
        double Value=0;
        verify(Convert(P,ExactInput(Inputs,P->GetName()),Value));
        Store(P,P->ContainerPtrToValuePtr<void>(Frame.GetStructMemory()),Value);
    }
    Actor->ProcessEvent(Fn,Frame.GetStructMemory());
}

bool FSetupValue::Bind(const FObject& Args,UWorld* W,APawn* Pawn,const FLiveReads& Reads,FString& Reason)
{
    Reason=TEXT("policy");
    Path=Field(Args,TEXT("path"));
    Requested=Args->TryGetField(TEXT("value"));
    FString Subject,Handle;
    if (Args->Values.Num()!=2 || !Requested || Path.Len()>256 || !Path.Split(TEXT(":"),&Subject,&Member) ||
        Member.IsEmpty() || PrivateName(Member)) return false;
    for (const TCHAR* Delimiter:{TEXT(":"),TEXT("/"),TEXT("."),TEXT("["),TEXT("#"),TEXT("]")})
        if (Member.Contains(Delimiter)) return false;
    if (!Subject.Split(TEXT("/"),&Handle,&Component)) Handle=Subject;
    else if (Component.IsEmpty() || Component.Contains(TEXT("/")) || PrivateName(Component)) return false;
    if (!Resolve(Handle,W,Pawn,Reads)) return false;
    Object=Actor.Get();
    if (!Component.IsEmpty())
    {
        Object.Reset();
        for (auto* C:Actor->GetComponents())
            if (IsValid(C) && C->GetName()==Component)
            {
                if (Object.IsValid()) return false;
                Object=C;
            }
        if (!Object.IsValid()) return Refuse(&Reason,TEXT("not_found"));
    }
    Type=Object->GetClass();
    Identity=Type->FindPropertyByName(FName(*Member,FNAME_Find));
    if (!Identity || Identity->GetName()!=Member) return Refuse(&Reason,TEXT("not_found"));
    Owner=Identity->GetOwnerClass();
    if (!Owner.IsValid()) return false;
    Revision=Type->FieldPathSerialNumber;
    OwnerRevision=Owner->FieldPathSerialNumber;
    Net=Identity->HasAnyPropertyFlags(CPF_Net);
    auto* P=Check(W,Pawn,&Reason);
    return P && Convert(P,Requested,Storage);
}

FProperty* FSetupValue::Check(UWorld* W,APawn* Pawn,FString* Reason) const
{
    auto* A=Actor.Get();
    auto* O=Object.Get();
    if (!Live(W,Pawn) || !O || O->GetClass()!=Type.Get() || Infrastructure(O) ||
        !Owner.IsValid() || Type->FieldPathSerialNumber!=Revision || Owner->FieldPathSerialNumber!=OwnerRevision) return nullptr;
    if (!Component.IsEmpty())
    {
        auto* C=Cast<UActorComponent>(O);
        if (!C || C->GetOwner()!=A || C->GetWorld()!=W || !C->IsRegistered() ||
            !A->GetComponents().Contains(C) || C->GetName()!=Component) return nullptr;
    }
    auto* P=Type->FindPropertyByName(FName(*Member,FNAME_Find));
    double Previous=0,Value=0;
    if (!P || P!=Identity || P->GetOwnerClass()!=Owner.Get() || Net!=P->HasAnyPropertyFlags(CPF_Net) ||
        !Writable(P,Owner.Get(),Reason) || !Convert(P,Requested,Value,Reason) || !Read(P,O,Previous)) return nullptr;
    return P;
}

bool FSetupValue::Observe(FProperty* P,const FObject& Row,const TCHAR* Key) const
{
    double Value=0;
    if (!Read(P,Object.Get(),Value)) return false;
    if (CastField<FBoolProperty>(P)) Row->SetBoolField(Key,Value!=0);
    else Row->SetNumberField(Key,Value);
    return Value==Storage;
}

void FSetupValue::Write(FProperty* P,const FObject& Row) const
{
    Row->SetStringField(TEXT("path"),Path);
    Row->SetBoolField(TEXT("direct"),true);
    Row->SetField(TEXT("requested"),Requested);
    Row->SetStringField(TEXT("precision"),CastField<FFloatProperty>(P) ? TEXT("float32") : TEXT("exact"));
    Observe(P,Row,TEXT("before"));
    void* Data=P->ContainerPtrToValuePtr<void>(Object.Get());
    Store(P,Data,Storage);
    if (Net)
    {
        Row->SetBoolField(TEXT("replicated"),true);
        Row->SetStringField(TEXT("write_scope"),TEXT("standalone_local"));
        Row->SetStringField(TEXT("warning"),TEXT("Local storage only. PawnWire sends no network update and calls no OnRep."));
    }
}
}
