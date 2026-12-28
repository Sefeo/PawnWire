// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "StatePath.h"
#include "Algo/LevenshteinDistance.h"
#include "Components/ActorComponent.h"
#include "Engine/Level.h"
#include "Engine/GameInstance.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/GameStateBase.h"
#include "GameFramework/PlayerState.h"
#include "GameplayTagAssetInterface.h"
#include "GameplayTagContainer.h"
#include "UObject/EnumProperty.h"
#include "UObject/UnrealType.h"

namespace PawnWire
{
namespace
{
constexpr int32 MaxSegments=8, MaxReferences=4, MaxText=160, MaxRows=40;
// A double holds every integer up to here. A larger one is compared as text.
constexpr int64 ExactInteger=1ll<<53;

bool Exposed(const FProperty* P)
{
    return P->HasAnyPropertyFlags(CPF_BlueprintVisible|CPF_Edit) &&
        !P->HasAnyPropertyFlags(CPF_Deprecated|CPF_EditorOnly);
}

// A member of a user defined struct has a generated name. Its authored name is the one people see.
FString Named(const UStruct* Type,const FProperty* P) { return Type->GetAuthoredNameForField(P); }

const FProperty* FindMember(const UStruct* Type,const FString& Name)
{
    if (const auto* P=Type->FindPropertyByName(FName(*Name))) return P;
    for (TFieldIterator<FProperty> It(Type); It; ++It)
        if (Named(Type,*It).Equals(Name,ESearchCase::IgnoreCase)) return *It;
    return nullptr;
}

void Similar(const UStruct* Type,const FString& Name,const FObject& Help)
{
    TArray<TPair<int32,FString>> Found;
    const FString Wanted=Name.ToLower();
    for (TFieldIterator<FProperty> It(Type); It; ++It)
    {
        const FString Other=Named(Type,*It);
        if (!Exposed(*It) || PrivateName(Other)) continue;
        const FString Lower=Other.ToLower();
        const bool Part=Lower.Contains(Wanted) || (Lower.Len()>2 && Wanted.Contains(Lower));
        const int32 Distance=Part ? 0 : Algo::LevenshteinDistance(FStringView(Lower),FStringView(Wanted));
        if (Distance<=FMath::Max(2,Wanted.Len()/2)) Found.Emplace(Distance,Other);
    }
    Found.StableSort([](const TPair<int32,FString>& A,const TPair<int32,FString>& B){return A.Key<B.Key;});
    FValues Names;
    for (int32 I=0; I<FMath::Min(5,Found.Num()); ++I) Names.Add(MakeShared<FJsonValueString>(Found[I].Value));
    Help->SetArrayField(TEXT("similar"),Names);
}

// The kind of value a property holds. Unset for one that is not a single value.
TOptional<EStateType> LeafType(const FProperty* P)
{
    if (CastField<FBoolProperty>(P)) return EStateType::Bool;
    if (CastField<FEnumProperty>(P) || CastField<FNameProperty>(P)) return EStateType::Name;
    if (const auto* N=CastField<FNumericProperty>(P))
        return N->GetIntPropertyEnum() ? EStateType::Name : N->IsFloatingPoint() ? EStateType::Number : EStateType::Integer;
    if (CastField<FStrProperty>(P) || CastField<FTextProperty>(P)) return EStateType::Text;
    return {};
}

// Takes the text, so that a short one is not copied again on every tick of a series.
void SetText(FStateValue& Out,FString Text,EStateType Type)
{
    int32 Count=FMath::Min(Text.Len(),MaxText);
    if (Count<Text.Len())
    {
        if (Count && Text[Count-1]>=0xd800 && Text[Count-1]<=0xdbff) --Count;
        Text.LeftInline(Count);
    }
    Out.Text=MoveTemp(Text);
    Out.Type=Type;
}

void ReadLeaf(const FProperty* P,const void* Data,FStateValue& Out)
{
    if (const auto* B=CastField<FBoolProperty>(P))
    {
        Out.Type=EStateType::Bool;
        Out.Bool=B->GetPropertyValue(Data);
    }
    else if (const auto* E=CastField<FEnumProperty>(P))
    {
        const int64 V=E->GetUnderlyingProperty()->GetSignedIntPropertyValue(Data);
        SetText(Out,E->GetEnum()->GetAuthoredNameStringByValue(V),EStateType::Name);
    }
    else if (const auto* N=CastField<FNumericProperty>(P))
    {
        if (const auto* Enum=N->GetIntPropertyEnum())
            return SetText(Out,Enum->GetAuthoredNameStringByValue(N->GetSignedIntPropertyValue(Data)),EStateType::Name);
        if (N->IsFloatingPoint())
        {
            Out.Type=EStateType::Number;
            Out.Number=N->GetFloatingPointPropertyValue(Data);
            if (!FMath::IsFinite(Out.Number)) Out.Reason=TEXT("not_finite");
        }
        else if (CastField<FUInt64Property>(P) && N->GetUnsignedIntPropertyValue(Data)>uint64(ExactInteger))
            SetText(Out,LexToString(N->GetUnsignedIntPropertyValue(Data)),EStateType::Text);
        else
        {
            const int64 V=N->GetSignedIntPropertyValue(Data);
            if (V>ExactInteger || V<-ExactInteger) return SetText(Out,LexToString(V),EStateType::Text);
            Out.Type=EStateType::Integer;
            Out.Number=double(V);
        }
    }
    else if (const auto* S=CastField<FStrProperty>(P)) SetText(Out,S->GetPropertyValue(Data),EStateType::Text);
    else if (const auto* Name=CastField<FNameProperty>(P)) SetText(Out,Name->GetPropertyValue(Data).ToString(),EStateType::Name);
    else if (const auto* T=CastField<FTextProperty>(P)) SetText(Out,T->GetPropertyValue(Data).ToString(),EStateType::Text);
    else Out.Reason=TEXT("unsupported_type");
}

// A reference that a path may follow. Soft, lazy and class references are not.
const UClass* ReferenceClass(const FProperty* P)
{
    if (CastField<FClassProperty>(P)) return nullptr;
    if (const auto* O=CastField<FObjectProperty>(P)) return O->PropertyClass;
    if (const auto* W=CastField<FWeakObjectProperty>(P)) return W->PropertyClass;
    return nullptr;
}

UActorComponent* FindPart(AActor* Actor,const FString& Name)
{
    for (UActorComponent* C:Actor->GetComponents())
        if (IsValid(C) && C->GetName()==Name) return C;
    return nullptr;
}

// Found by name, so that PawnWire needs no GameplayAbilities module. Kept, since a series asks every tick.
const UClass* AbilityClass()
{
    static TWeakObjectPtr<const UClass> Found;
    if (!Found.IsValid())
        Found=FindObject<UClass>(nullptr,TEXT("/Script/GameplayAbilities.AbilitySystemComponent"));
    return Found.Get();
}

// The ability component of the subject, else of the player state behind a pawn or controller.
UObject* AbilitySystem(UObject* Subject)
{
    const UClass* Type=AbilityClass();
    if (!Type || !Subject) return nullptr;
    if (Subject->IsA(Type)) return Subject;
    auto* Actor=Cast<AActor>(Subject);
    if (!Actor) return nullptr;
    auto OfActor=[Type](AActor* A)->UObject*
    {
        if (!IsValid(A)) return nullptr;
        for (UActorComponent* C:A->GetComponents())
            if (IsValid(C) && C->IsA(Type)) return C;
        return nullptr;
    };
    if (UObject* Found=OfActor(Actor)) return Found;
    APlayerState* State=nullptr;
    if (const auto* Pawn=Cast<APawn>(Actor)) State=Pawn->GetPlayerState();
    else if (const auto* PC=Cast<APlayerController>(Actor)) State=PC->GetPlayerState<APlayerState>();
    return OfActor(State);
}

// The attribute sets that an ability component spawned. SpawnedAttributes is not Blueprint visible,
// so this is the one deliberate exception to the exposure rule.
using FAttributeSets=TArray<UObject*,TInlineAllocator<8>>;
FAttributeSets AttributeSets(UObject* System)
{
    FAttributeSets Sets;
    if (!System) return Sets;
    // Looked up once. It belongs to the native component class, which no Blueprint compile touches.
    static TWeakObjectPtr<const UClass> Native;
    static const FArrayProperty* Array=nullptr;
    if (Native.Get()!=AbilityClass())
    {
        Native=AbilityClass();
        Array=Native.IsValid() ? FindFProperty<FArrayProperty>(Native.Get(),TEXT("SpawnedAttributes")) : nullptr;
    }
    const auto* Inner=Array ? CastField<FObjectProperty>(Array->Inner) : nullptr;
    if (!Inner) return Sets;
    FScriptArrayHelper List(Array,Array->ContainerPtrToValuePtr<void>(System));
    for (int32 I=0; I<FMath::Min(List.Num(),32); ++I)
        if (UObject* Set=Inner->GetObjectPropertyValue(List.GetRawPtr(I)); IsValid(Set)) Sets.Add(Set);
    return Sets;
}

// An attribute is a GameplayAttributeData struct or a plain float. Null for any other property.
const FFloatProperty* AttributeValue(const FProperty* P)
{
    if (const auto* F=CastField<FFloatProperty>(P)) return F;
    const auto* S=CastField<FStructProperty>(P);
    if (!S) return nullptr;
    static TWeakObjectPtr<const UScriptStruct> Base;
    if (!Base.IsValid())
        Base=FindObject<UScriptStruct>(nullptr,TEXT("/Script/GameplayAbilities.GameplayAttributeData"));
    if (!Base.IsValid() || !S->Struct->IsChildOf(Base.Get())) return nullptr;
    return FindFProperty<FFloatProperty>(S->Struct,TEXT("CurrentValue"));
}

bool ReadAttributeFrom(const UObject* Set,const FProperty* P,FStateValue& Out)
{
    const auto* Value=AttributeValue(P);
    if (!Value) return false;
    const void* Data=P->ContainerPtrToValuePtr<void>(Set);
    if (CastField<FStructProperty>(P)) Data=Value->ContainerPtrToValuePtr<void>(Data);
    Out.Type=EStateType::Number;
    Out.Number=Value->GetPropertyValue(Data);
    if (!FMath::IsFinite(Out.Number)) Out.Reason=TEXT("not_finite");
    return true;
}
}

bool PrivateName(const FString& Name)
{
    for (auto Word:{TEXT("Password"),TEXT("Secret"),TEXT("Token"),TEXT("Credential"),TEXT("PrivateKey"),
                    TEXT("ApiKey"),TEXT("Auth"),TEXT("Email"),TEXT("Chat"),TEXT("UserInput")})
        if (Name.Contains(Word)) return true;
    return false;
}

bool NoisyName(const FString& Name)
{
    for (auto Word:{TEXT("Timestamp"),TEXT("FrameCount"),TEXT("Elapsed"),TEXT("TimeSeconds")})
        if (Name.Contains(Word)) return true;
    return Name.Equals(TEXT("NowMs"),ESearchCase::IgnoreCase) || Name.Equals(TEXT("Tick"),ESearchCase::IgnoreCase);
}

bool ResolveWorldSubject(UWorld& World,APlayerController* PC,const FString& Subject,FStateSubject& Out)
{
    if (Subject==TEXT("pawn"))
    {
        Out.Object=PC ? PC->GetPawn() : nullptr;
        if (!Out.Object) Out.Reason=TEXT("requires_pawn");
        return true;
    }
    if (Subject==TEXT("pc")) Out.Object=PC;
    else if (Subject==TEXT("ps")) Out.Object=PC ? PC->GetPlayerState<APlayerState>() : nullptr;
    else if (Subject==TEXT("gs")) Out.Object=World.GetGameState();
    else if (Subject==TEXT("gm")) Out.Object=World.GetAuthGameMode();
    else if (Subject==TEXT("gi")) Out.Object=World.GetGameInstance();
    else if (Subject.StartsWith(TEXT("actor(")) && Subject.EndsWith(TEXT(")")))
    {
        const FString Name=Subject.Mid(6,Subject.Len()-7);
        Out.Count=0;
        for (const ULevel* Level:World.GetLevels())
        {
            if (!Level || !Level->bIsVisible) continue;
            for (AActor* A:Level->Actors)
                if (IsValid(A) && !A->IsActorBeingDestroyed() && (A->GetName()==Name || A->GetClass()->GetName()==Name))
                {
                    Out.Object=A;
                    ++Out.Count;
                }
        }
        if (Out.Count!=1) { Out.Object=nullptr; Out.Reason=TEXT("ambiguous_actor"); }
        return true;
    }
    else return false;
    if (!Out.Object) Out.Reason=TEXT("null_object");
    return true;
}

TSharedPtr<FJsonValue> FStateValue::Json() const
{
    if (!Available()) return MakeShared<FJsonValueNull>();
    if (Type==EStateType::Bool) return MakeShared<FJsonValueBoolean>(Bool);
    // Nine digits tell any two floats apart, and hide the digits a float does not have.
    if (Type==EStateType::Number)
        return MakeShared<FJsonValueNumber>(Number==FMath::RoundToDouble(Number) ? Number :
            FCString::Atod(*FString::Printf(TEXT("%.9g"),Number)));
    if (Type==EStateType::Integer) return MakeShared<FJsonValueNumber>(Number);
    return MakeShared<FJsonValueString>(Text);
}

// The engine raises this when it destroys a type's properties, as compiling a Blueprint does.
static int32 LayoutCount(const UStruct* Type)
{
#if WITH_EDITORONLY_DATA
    return Type->FieldPathSerialNumber;
#else
    return 0;    // Nothing is compiled again outside the editor.
#endif
}

const FProperty* FStatePath::FKept::Get(const UStruct* Type) const
{
    const UStruct* Owner=Declared.Get();
    return Owner && Searched.Get()==Type && LayoutCount(Type)==SearchedCount && LayoutCount(Owner)==DeclaredCount ?
        Property : nullptr;
}

void FStatePath::FKept::Set(const UStruct* Type,const FProperty* Found)
{
    Property=Found;
    Searched=Type;
    Declared=Found->GetOwnerStruct();
    SearchedCount=LayoutCount(Type);
    DeclaredCount=Declared.IsValid() ? LayoutCount(Declared.Get()) : 0;
}

FString FStatePath::Parse(const FString& Path)
{
    Source=Path;
    if (Path.IsEmpty() || Path.Len()>256) return TEXT("invalid_path");
    int32 At=0;
    if (Path.StartsWith(TEXT("actor(")))
    {
        At=Path.Find(TEXT(")"));
        if (At<7) return TEXT("invalid_path");
        ++At;
    }
    else while (At<Path.Len() && Path[At]!='/' && Path[At]!=':' && Path[At]!='#') ++At;
    Subject=Path.Left(At);
    if (Subject.IsEmpty()) return TEXT("invalid_path");
    if (At<Path.Len() && Path[At]=='/')
    {
        int32 End=++At;
        while (End<Path.Len() && Path[End]!=':' && Path[End]!='#') ++End;
        Component=Path.Mid(At,End-At);
        At=End;
        if (Component.IsEmpty()) return TEXT("invalid_path");
        if (PrivateName(Component)) return TEXT("filtered_name");
    }
    if (At>=Path.Len()) return TEXT("invalid_path");
    const TCHAR Separator=Path[At++];
    const FString Rest=Path.Mid(At);
    if (Separator=='#')
    {
        if (Rest==TEXT("exists")) { Kind=EKind::Exists; return {}; }
        if (Rest.StartsWith(TEXT("attr:"))) Kind=EKind::Attribute;
        else if (Rest.StartsWith(TEXT("tag:"))) Kind=EKind::Tag;
        else return TEXT("invalid_path");
        Member=Rest.Mid(Kind==EKind::Attribute ? 5 : 4);
        if (Member.IsEmpty()) return TEXT("invalid_path");
        return PrivateName(Member) ? TEXT("filtered_name") : TEXT("");
    }
    if (Separator!=':') return TEXT("invalid_path");
    TArray<FString> Parts;
    Rest.ParseIntoArray(Parts,TEXT("."),false);
    if (Parts.Num()>MaxSegments) return TEXT("too_deep");
    for (FString Piece:Parts)
    {
        FSegment Segment;
        int32 Open=INDEX_NONE;
        if (Piece.FindChar('[',Open))
        {
            const FString Number=Piece.Mid(Open+1,Piece.Len()-Open-2);
            if (!Piece.EndsWith(TEXT("]")) || Number.IsEmpty() || Number.Len()>6) return TEXT("invalid_path");
            for (const TCHAR C:Number) if (!FChar::IsDigit(C)) return TEXT("invalid_path");
            Segment.Index=FCString::Atoi(*Number);
            Piece.LeftInline(Open);
        }
        if (Piece.IsEmpty() || Piece.Len()>128) return TEXT("invalid_path");
        if (PrivateName(Piece)) return TEXT("filtered_name");
        Segment.Name=Piece;
        Segments.Add(MoveTemp(Segment));
    }
    return Segments.IsEmpty() ? TEXT("invalid_path") : TEXT("");
}

FString FStatePath::Compile(const FString& Path,const FSubjectResolver& Resolve,const FObject& Help)
{
    *this=FStatePath{};
    Help->SetStringField(TEXT("path"),Path);
    FString Reason=Parse(Path);
    if (!Reason.IsEmpty()) return Reason;
    return Bind(Resolve(Subject),Help);
}

FString FStatePath::Bind(const FStateSubject& Found,const FObject& Help,UActorComponent* Use)
{
    FString Reason;
    if (Found.Count!=INDEX_NONE && Found.Count!=1) Help->SetNumberField(TEXT("count"),Found.Count);
    if (!Found.Object)
    {
        if (Found.Gone && Kind==EKind::Exists) { Leaf=EStateType::Bool; return {}; }
        return Found.Reason.IsEmpty() ? FString(TEXT("unknown_subject")) : Found.Reason;
    }
    Root=Found.Object;
    SubjectClass=Found.Object->GetClass()->GetName().Left(128);
    if (!Component.IsEmpty())
    {
        auto* Actor=Cast<AActor>(Found.Object);
        Part=!Actor ? nullptr : Use && Use->GetOwner()==Actor ? Use : FindPart(Actor,Component);
        if (!Part.IsValid())
        {
            FValues Names;
            if (Actor) for (const UActorComponent* C:Actor->GetComponents())
                if (C && Names.Num()<16 && !PrivateName(C->GetName()))
                    Names.Add(MakeShared<FJsonValueString>(C->GetName().Left(128)));
            Help->SetArrayField(TEXT("components"),Names);
            return TEXT("no_component");
        }
    }
    UObject* Object=Target();
    FStateValue Value;
    if (Kind==EKind::Property)
    {
        Reason=Walk(Object,Value,true,Help);
        return Reason;
    }
    if (Kind==EKind::Exists) { Leaf=EStateType::Bool; return {}; }
    if (Kind==EKind::Attribute) { Leaf=EStateType::Number; return ReadAttribute(Object,Value,Help); }
    Leaf=EStateType::Bool;
    return ReadTag(Object,Value);
}

TArray<FStateLink> FStatePath::Links()
{
    TArray<FStateLink> Out;
    UObject* Object=Target();
    if (!Object) return Out;
    if (Kind==EKind::Attribute)
    {
        UObject* System=AbilitySystem(Object);
        if (!System) return Out;
        Out.Add({System,nullptr,false});
        for (UObject* Set:AttributeSets(System))
            if (const FProperty* P=FindMember(Set->GetClass(),Member); P && AttributeValue(P))
                Out.Add({Set,P,false});
        return Out;
    }
    FStateLink Link{Object,nullptr,false};
    const UStruct* Type=Object->GetClass();
    const void* Data=Object;
    for (int32 I=0; Kind==EKind::Property && I<Segments.Num(); ++I)
    {
        const FSegment& Segment=Segments[I];
        const FProperty* P=FindMember(Type,Segment.Name);
        if (!P) break;
        if (!Link.Property) Link.Property=P;
        else if (P->HasAnyPropertyFlags(CPF_RepSkip)) Link.Skipped=true;
        const FProperty* Value=P;
        const void* Ptr=Data ? P->ContainerPtrToValuePtr<void>(Data) : nullptr;
        if (P->ArrayDim>1 && Data) Ptr=P->ContainerPtrToValuePtr<void>(Data,FMath::Clamp(Segment.Index,0,P->ArrayDim-1));
        else if (const auto* Array=CastField<FArrayProperty>(P); Array && Segment.Index!=INDEX_NONE)
        {
            Value=Array->Inner;
            if (Data)
            {
                FScriptArrayHelper List(Array,Ptr);
                Ptr=Segment.Index<List.Num() ? List.GetRawPtr(Segment.Index) : nullptr;
            }
        }
        if (I==Segments.Num()-1) break;
        if (const auto* Struct=CastField<FStructProperty>(Value)) { Type=Struct->Struct; Data=Ptr; }
        else if (const UClass* Declared=ReferenceClass(Value))
        {
            UObject* Next=nullptr;
            if (Ptr)
            {
                if (const auto* Weak=CastField<FWeakObjectProperty>(Value)) Next=Weak->GetObjectPropertyValue(Ptr);
                else Next=CastFieldChecked<FObjectProperty>(Value)->GetObjectPropertyValue(Ptr);
            }
            Out.Add(Link);
            if (!IsValid(Next)) return Out;
            Link={Next,nullptr,false};
            Type=Next->GetClass();
            Data=Next;
        }
        else break;    // An array's length.
    }
    Out.Add(Link);
    return Out;
}

UObject* FStatePath::Target()
{
    UObject* Object=Root.Get();
    if (const auto* Actor=Cast<AActor>(Object); Actor && Actor->IsActorBeingDestroyed()) return nullptr;
    if (!Object || Component.IsEmpty()) return Object;
    if (auto* Found=Part.Get()) return Found;
    Part=FindPart(CastChecked<AActor>(Object),Component);
    return Part.Get();
}

bool FStatePath::Destroyed() const
{
    const UObject* Object=Root.Get();
    const auto* Actor=Cast<AActor>(Object);
    return !Root.IsExplicitlyNull() && (!Object || (Actor && Actor->IsActorBeingDestroyed()));
}

// Compiling resolves against the declared class past a null reference, so that a weapon which
// does not exist yet is not an invalid path.
FString FStatePath::Walk(UObject* Object,FStateValue& Out,bool Compiling,const FObject& Help)
{
    const UStruct* Type=Object->GetClass();
    const void* Data=Object;
    int32 References=0;
    Count=false;
    for (int32 I=0; I<Segments.Num(); ++I)
    {
        FSegment& Segment=Segments[I];
        const FProperty* P=Segment.Kept.Get(Type);
        if (!P)
        {
            P=FindMember(Type,Segment.Name);
            if (!P)
            {
                if (!Compiling) return TEXT("class_changed");
                Help->SetStringField(TEXT("class"),Type->GetName().Left(128));
                Similar(Type,Segment.Name,Help);
                // Past a null reference, only a subclass could still have it.
                return Data ? TEXT("no_property") : TEXT("null_object");
            }
            if (PrivateName(Named(Type,P))) return TEXT("filtered_name");
            if (!Exposed(P)) return TEXT("not_exposed");
            Segment.Kept.Set(Type,P);
        }
        const bool Last=I==Segments.Num()-1;
        const bool Length=I==Segments.Num()-2 && Segment.Index==INDEX_NONE &&
            Segments.Last().Index==INDEX_NONE && Segments.Last().Name.Equals(TEXT("num"),ESearchCase::IgnoreCase);
        const FProperty* Value=P;
        const void* Ptr=Data ? P->ContainerPtrToValuePtr<void>(Data) : nullptr;
        if (P->ArrayDim>1)
        {
            if (Length)
            {
                Count=true;
                Leaf=Out.Type=EStateType::Integer;
                Out.Number=P->ArrayDim;
                return Data ? TEXT("") : Compiling ? TEXT("") : TEXT("null_reference");
            }
            if (Segment.Index==INDEX_NONE || Segment.Index>=P->ArrayDim) return TEXT("invalid_index");
            if (Data) Ptr=P->ContainerPtrToValuePtr<void>(Data,Segment.Index);
        }
        else if (const auto* Array=CastField<FArrayProperty>(P))
        {
            if (Length)
            {
                Count=true;
                Leaf=Out.Type=EStateType::Integer;
                if (Data) Out.Number=FScriptArrayHelper(Array,Ptr).Num();
                return Data || Compiling ? TEXT("") : TEXT("null_reference");
            }
            if (Segment.Index==INDEX_NONE) return Compiling ? TEXT("not_a_value") : TEXT("class_changed");
            Value=Array->Inner;
            if (Data)
            {
                FScriptArrayHelper List(Array,Ptr);
                if (Segment.Index<List.Num()) Ptr=List.GetRawPtr(Segment.Index);
                else if (Compiling) { Data=nullptr; Ptr=nullptr; }    // It may still be filled.
                else return TEXT("out_of_bounds");
            }
        }
        else if (Segment.Index!=INDEX_NONE) return TEXT("invalid_index");

        if (Last)
        {
            const auto Single=LeafType(Value);
            if (!Single)
            {
                const auto* Struct=CastField<FStructProperty>(Value);
                if (!Struct && !ReferenceClass(Value) && !CastField<FArrayProperty>(Value)) return TEXT("unsupported_type");
                if (Struct)
                {
                    FValues Names;
                    for (TFieldIterator<FProperty> It(Struct->Struct); It && Names.Num()<16; ++It)
                        if (Exposed(*It) && !PrivateName(Named(Struct->Struct,*It)))
                            Names.Add(MakeShared<FJsonValueString>(Named(Struct->Struct,*It)));
                    Help->SetArrayField(TEXT("members"),Names);
                }
                Help->SetStringField(TEXT("hint"),ReferenceClass(Value) ? TEXT("Name a property of the object after a dot.") :
                    Struct ? TEXT("Name a member after a dot.") : TEXT("Use an index such as [0], or .num."));
                return TEXT("not_a_value");
            }
            // A condition was parsed for the type found at preflight.
            if (!Compiling && *Single!=Leaf) return TEXT("class_changed");
            Leaf=*Single;
            Out.Type=Leaf;
            if (!Data) return Compiling ? TEXT("") : TEXT("null_reference");
            ReadLeaf(Value,Ptr,Out);
            return Out.Reason;
        }
        if (const auto* Struct=CastField<FStructProperty>(Value))
        {
            Type=Struct->Struct;
            Data=Ptr;
        }
        else if (const UClass* Declared=ReferenceClass(Value))
        {
            if (++References>MaxReferences) return TEXT("too_deep");
            UObject* Next=nullptr;
            if (Data)
            {
                if (const auto* Weak=CastField<FWeakObjectProperty>(Value)) Next=Weak->GetObjectPropertyValue(Ptr);
                else Next=CastFieldChecked<FObjectProperty>(Value)->GetObjectPropertyValue(Ptr);
            }
            const auto* Actor=Cast<AActor>(Next);
            if (!IsValid(Next) || (Actor && Actor->IsActorBeingDestroyed()))
            {
                if (!Compiling) return TEXT("null_reference");
                Type=Declared;
                Data=nullptr;
            }
            else
            {
                Type=Next->GetClass();
                Data=Next;
            }
        }
        else
        {
            Help->SetStringField(TEXT("hint"),Segment.Name+TEXT(" holds no members."));
            return Compiling ? TEXT("no_property") : TEXT("class_changed");
        }
    }
    return TEXT("invalid_path");
}

FString FStatePath::ReadAttribute(UObject* Object,FStateValue& Out,const FObject& Help)
{
    Out.Type=EStateType::Number;
    UObject* System=AbilitySystem(Object);
    if (!System) return AbilityClass() ? TEXT("no_ability_component") : TEXT("abilities_unavailable");
    const FAttributeSets Sets=AttributeSets(System);
    // The cached set must still be one the component holds.
    if (UObject* Set=Attributes.Get(); Set && Sets.Contains(Set))
        if (const FProperty* P=Attribute.Get(Set->GetClass()))
            return ReadAttributeFrom(Set,P,Out) ? Out.Reason : FString(TEXT("no_attribute"));
    Attributes.Reset();
    int32 Found=0;
    for (UObject* Set:Sets)
    {
        const FProperty* P=FindMember(Set->GetClass(),Member);
        if (!P || !AttributeValue(P)) continue;
        Attributes=Set;
        Attribute.Set(Set->GetClass(),P);
        ++Found;
    }
    if (Found==1)
        return ReadAttributeFrom(Attributes.Get(),Attribute.Get(Attributes->GetClass()),Out) ? Out.Reason :
            FString(TEXT("no_attribute"));
    Attributes.Reset();
    if (Found) { Help->SetNumberField(TEXT("count"),Found); return TEXT("ambiguous_attribute"); }
    FValues Names;
    for (const UObject* Set:Sets)
        for (TFieldIterator<FProperty> It(Set->GetClass()); It && Names.Num()<16; ++It)
            if (AttributeValue(*It) && !PrivateName(It->GetName()))
                Names.Add(MakeShared<FJsonValueString>(It->GetName()));
    Help->SetArrayField(TEXT("attributes"),Names);
    return TEXT("no_attribute");
}

FString FStatePath::ReadTag(UObject* Object,FStateValue& Out)
{
    if (!Tag.IsValid()) Tag=FGameplayTag::RequestGameplayTag(FName(*Member),false);
    if (!Tag.IsValid()) return TEXT("unknown_tag");
    const auto* Tags=Cast<IGameplayTagAssetInterface>(Object);
    if (!Tags) Tags=Cast<IGameplayTagAssetInterface>(AbilitySystem(Object));
    if (!Tags) return TEXT("no_tags");
    Out.Type=EStateType::Bool;
    Out.Bool=Tags->HasMatchingGameplayTag(Tag);
    return {};
}

FStateValue FStatePath::Read()
{
    FStateValue Out;
    Out.Type=Leaf;
    UObject* Object=Target();
    if (Kind==EKind::Exists) { Out.Bool=Object!=nullptr; return Out; }
    if (!Object)
    {
        Out.Reason=Destroyed() || Root.IsExplicitlyNull() ? TEXT("subject_gone") : TEXT("component_gone");
        return Out;
    }
    if (!Notes) Notes=MakeShared<FJsonObject>();
    Out.Reason=Kind==EKind::Property ? Walk(Object,Out,false,Notes) :
        Kind==EKind::Attribute ? ReadAttribute(Object,Out,Notes) : ReadTag(Object,Out);
    if (Out.Reason==TEXT("no_attribute") || Out.Reason==TEXT("no_ability_component")) Out.Reason=TEXT("attribute_gone");
    return Out;
}

FString FStateCondition::Compile(const FObject& Condition,const FSubjectResolver& Resolve,const FObject& Help)
{
    if (const FString Reason=Expect(Condition); !Reason.IsEmpty()) return Reason;
    if (const FString Reason=Path.Compile(Field(Condition,TEXT("path")),Resolve,Help); !Reason.IsEmpty()) return Reason;
    return Check(Path.Type());
}

FString FStateCondition::Expect(const FObject& Condition)
{
    Op=Field(Condition,TEXT("cmp"));
    const TSharedPtr<FJsonValue> Value=Condition->TryGetField(TEXT("value"));
    if (!Value || (Value->Type!=EJson::String && Value->Type!=EJson::Number && Value->Type!=EJson::Boolean))
        return TEXT("invalid_condition");
    Expected=Value->Type==EJson::Boolean ? FString(Value->AsBool() ? TEXT("true") : TEXT("false")) :
        Value->Type==EJson::Number ? FString::SanitizeFloat(Value->AsNumber(),0) : Value->AsString();
    const bool Ordered=Op==TEXT(">") || Op==TEXT("<") || Op==TEXT(">=") || Op==TEXT("<=");
    if (!Ordered && Op!=TEXT("=") && Op!=TEXT("!=")) return TEXT("invalid_condition");
    return {};
}

FString FStateCondition::Check(EStateType Type)
{
    const bool Ordered=Op==TEXT(">") || Op==TEXT("<") || Op==TEXT(">=") || Op==TEXT("<=");
    if (Type==EStateType::Integer || Type==EStateType::Number)
        return LexTryParseString(Number,*Expected) && FMath::IsFinite(Number) ? TEXT("") : TEXT("invalid_value");
    if (Ordered) return TEXT("invalid_operator");
    if (Type==EStateType::Bool)
        return Expected==TEXT("true") || Expected==TEXT("false") ? TEXT("") : TEXT("invalid_value");
    return {};
}

bool FStateCondition::Match(const FStateValue& Value) const
{
    if (!Value.Available()) return false;
    if (Value.Type==EStateType::Integer || Value.Type==EStateType::Number)
    {
        // Integers compare exactly. A float within 0.0001, or a millionth of a large value, is equal.
        const double Tolerance=Value.Type==EStateType::Integer ? 0 : FMath::Max(1e-4,FMath::Abs(Number)*1e-6);
        const bool Equal=FMath::Abs(Value.Number-Number)<=Tolerance;
        if (Op==TEXT("=")) return Equal;
        if (Op==TEXT("!=")) return !Equal;
        if (Op==TEXT(">")) return !Equal && Value.Number>Number;
        if (Op==TEXT("<")) return !Equal && Value.Number<Number;
        if (Op==TEXT(">=")) return Equal || Value.Number>Number;
        return Equal || Value.Number<Number;
    }
    const bool Equal=Value.Type==EStateType::Bool ? Value.Bool==(Expected==TEXT("true")) :
        Value.Text.Equals(Expected,Value.Type==EStateType::Name ? ESearchCase::IgnoreCase : ESearchCase::CaseSensitive);
    return Op==TEXT("=") ? Equal : Op==TEXT("!=") && !Equal;
}

namespace
{
// 2 when the text begins a word of the name, 1 when it is only inside one, else 0. A word begins at the
// start, after anything that is not a letter, and at a capital that opens a new part, as HP does in MaxHP.
uint8 MatchTier(const FString& Name,const FString& Match)
{
    uint8 Found=0;
    for (int32 At=Name.Find(Match,ESearchCase::IgnoreCase); At!=INDEX_NONE; )
    {
        if (At==0 || !FChar::IsAlpha(Name[At-1]) || !FChar::IsAlpha(Name[At]) || (FChar::IsUpper(Name[At]) &&
            (FChar::IsLower(Name[At-1]) || (At+1<Name.Len() && FChar::IsLower(Name[At+1]))))) return 2;
        Found=1;
        // Find moves a start past the end back to the last character, which would find that match forever.
        At=At+1<Name.Len() ? Name.Find(Match,ESearchCase::IgnoreCase,ESearchDir::FromStart,At+1) : INDEX_NONE;
    }
    return Found;
}

struct FSearch
{
    // A property worth looking at, or a member of a struct property. Tier is that of its names.
    struct FEntry
    {
        const FProperty* Property;
        const FProperty* Member;
        FString Name;
        uint8 Tier;
        bool Own;
    };
    using FPlan=TArray<FEntry>;
    FString Match;
    double Deadline=0;
    TMap<const UClass*,FPlan> Plans;    // For one call only. A Blueprint compile destroys properties.
    TMap<const UClass*,TArray<TPair<const FProperty*,uint8>>> Attributes;
    FStateMatches* Out=nullptr;

    const FPlan& Plan(const UClass* Class)
    {
        if (const FPlan* Found=Plans.Find(Class)) return *Found;
        FPlan& New=Plans.Add(Class);
        for (TFieldIterator<FProperty> It(Class); It; ++It)
        {
            const FProperty* P=*It;
            const FString Name=Named(Class,P);
            if (!Exposed(P) || PrivateName(Name) || P->ArrayDim!=1) continue;
            const UStruct* Owner=P->GetOwnerStruct();
            const FString Package=Owner ? Owner->GetOutermost()->GetName() : FString();
            const bool Own=Package!=TEXT("/Script/Engine") && Package!=TEXT("/Script/CoreUObject");
            const uint8 Tier=MatchTier(Name,Match);
            // One that does not match is kept when it is the project's, for a component whose name does.
            if (const auto* Struct=CastField<FStructProperty>(P))
            {
                for (TFieldIterator<FProperty> Member(Struct->Struct); Member; ++Member)
                {
                    const FString Inner=Named(Struct->Struct,*Member);
                    if (!Exposed(*Member) || PrivateName(Inner)) continue;
                    const uint8 Best=FMath::Max(Tier,MatchTier(Inner,Match));
                    if (Best || Own) New.Add({P,*Member,Name+TEXT(".")+Inner,Best,Own});
                }
            }
            else if (Tier || Own) New.Add({P,nullptr,Name,Tier,Own});
        }
        return New;
    }

    void Add(bool Own,uint8 Tier,const FString& Path,const TCHAR* Type,const TSharedPtr<FJsonValue>& Value)
    {
        Out->Rows.Add({Path,Type,Value,{},Own,Tier==2});
    }

    void Leaf(bool Own,uint8 Tier,const FString& Path,const FProperty* P,const void* Data)
    {
        const auto Type=LeafType(P);
        if (!Type) return;
        FStateValue Value;
        ReadLeaf(P,Data,Value);
        static const TCHAR* Names[]={TEXT("bool"),TEXT("int"),TEXT("float"),TEXT("name"),TEXT("string")};
        if (Value.Available()) Add(Own,Tier,Path,Names[int32(Value.Type)],Value.Json());
    }

    // Prefix is the path so far, such as : or /Health: and Part the component's name.
    void Object(const UObject* Source,const FString& Prefix,const FString& Part={})
    {
        const FPlan& Found=Plan(Source->GetClass());
        const uint8 PartTier=Part.IsEmpty() ? 0 : MatchTier(Part,Match);
        for (const FEntry& Entry:Found)
        {
            // A matching component name brings its own properties, so Health finds HealthComponent:Current.
            const uint8 Tier=Entry.Own ? FMath::Max(Entry.Tier,PartTier) : Entry.Tier;
            if (!Tier) continue;
            const void* Data=Entry.Property->ContainerPtrToValuePtr<void>(Source);
            const FString Path=Prefix+Entry.Name;
            if (Entry.Member) Leaf(Entry.Own,Tier,Path,Entry.Member,Entry.Member->ContainerPtrToValuePtr<void>(Data));
            else if (const auto* Array=CastField<FArrayProperty>(Entry.Property))
                Add(Entry.Own,Tier,Path+TEXT(".num"),TEXT("int"),
                    MakeShared<FJsonValueNumber>(FScriptArrayHelper(Array,Data).Num()));
            else if (ReferenceClass(Entry.Property))
            {
                const UObject* Next=nullptr;
                if (const auto* Weak=CastField<FWeakObjectProperty>(Entry.Property)) Next=Weak->GetObjectPropertyValue(Data);
                else Next=CastFieldChecked<FObjectProperty>(Entry.Property)->GetObjectPropertyValue(Data);
                if (IsValid(Next))
                    Out->References.Add({Path,nullptr,{},Next->GetClass()->GetName().Left(128),Entry.Own,Tier==2});
            }
            else Leaf(Entry.Own,Tier,Path,Entry.Property,Data);
        }
    }

    const TArray<TPair<const FProperty*,uint8>>& SetPlan(const UClass* Class)
    {
        if (const auto* Found=Attributes.Find(Class)) return *Found;
        auto& New=Attributes.Add(Class);
        for (TFieldIterator<FProperty> It(Class); It; ++It)
            if (const uint8 Tier=PrivateName(It->GetName()) ? 0 : MatchTier(It->GetName(),Match)) New.Emplace(*It,Tier);
        return New;
    }

    void Search(UObject& Source,FStateMatches& Into)
    {
        Out=&Into;
        Object(&Source,TEXT(":"));
        if (auto* Actor=Cast<AActor>(&Source))
        {
            for (UActorComponent* C:Actor->GetComponents())
            {
                if (!IsValid(C) || PrivateName(C->GetName())) continue;
                // Time is the only limit: most components share a class, whose properties are worked out once.
                if (FPlatformTime::Seconds()>Deadline) { Into.Truncated=true; break; }
                Object(C,TEXT("/")+C->GetName()+TEXT(":"),C->GetName());
            }
        }
        if (UObject* System=AbilitySystem(&Source))
            for (const UObject* Set:AttributeSets(System))
                for (const auto& Attribute:SetPlan(Set->GetClass()))
                {
                    FStateValue Value;
                    if (!ReadAttributeFrom(Set,Attribute.Key,Value) || !Value.Available()) continue;
                    Add(true,Attribute.Value,TEXT("#attr:")+Attribute.Key->GetName(),TEXT("attribute"),Value.Json());
                }
        Into.Rows.StableSort([](const FStateMatch& A,const FStateMatch& B){ return A.Own && !B.Own; });
    }
};
}

TArray<FStateMatches> SearchState(const FString& Match,TConstArrayView<UObject*> Objects,double Deadline)
{
    FSearch Search;
    Search.Match=Match;
    Search.Deadline=Deadline;
    TArray<FStateMatches> Found;
    for (UObject* Object:Objects)
    {
        if (FPlatformTime::Seconds()>Deadline) break;
        Search.Search(*Object,Found.AddDefaulted_GetRef());
    }
    return Found;
}

int32 PreferWords(TArray<FStateMatches>& Found)
{
    const auto Word=[](const FStateMatch& M){ return M.Word; };
    const auto Inside=[](const FStateMatch& M){ return !M.Word; };
    if (!Found.ContainsByPredicate([&](const FStateMatches& One)
        { return One.Rows.ContainsByPredicate(Word) || One.References.ContainsByPredicate(Word); })) return 0;
    int32 Others=0;
    for (FStateMatches& One:Found) Others+=One.Rows.RemoveAll(Inside)+One.References.RemoveAll(Inside);
    return Others;
}

TSharedPtr<FJsonValue> MatchRow(const FStateMatch& Match,const FString& Subject)
{
    auto Row=MakeShared<FJsonObject>();
    Row->SetStringField(TEXT("path"),Subject+Match.Path);
    if (Match.Type)
    {
        Row->SetStringField(TEXT("type"),Match.Type);
        Row->SetField(TEXT("value"),Match.Value);
    }
    else Row->SetStringField(TEXT("class"),Match.Class);
    return MakeShared<FJsonValueObject>(Row);
}

FObject ListState(UObject& Object,const FString& Subject,const FString& Match,bool All)
{
    UObject* Only[]={&Object};
    TArray<FStateMatches> Found=SearchState(Match,Only,FPlatformTime::Seconds()+MaxSearchSeconds);
    const int32 Others=All ? 0 : PreferWords(Found);
    if (Found.IsEmpty()) Found.AddDefaulted_GetRef().Truncated=true;
    const FStateMatches& Listing=Found[0];
    FValues Rows, References;
    for (int32 I=0; I<FMath::Min(MaxRows,Listing.Rows.Num()); ++I) Rows.Add(MatchRow(Listing.Rows[I],Subject));
    for (int32 I=0; I<FMath::Min(8,Listing.References.Num()); ++I)
        References.Add(MatchRow(Listing.References[I],Subject));
    auto R=Status(TEXT("ok"));
    R->SetStringField(TEXT("subject"),Subject);
    R->SetStringField(TEXT("class"),Object.GetClass()->GetName().Left(128));
    R->SetArrayField(TEXT("rows"),Rows);
    if (References.Num()) R->SetArrayField(TEXT("references"),References);
    if (Others) R->SetNumberField(TEXT("other_matches"),Others);
    R->SetBoolField(TEXT("truncated"),Listing.Truncated || Listing.Rows.Num()>MaxRows);
    return R;
}
}
