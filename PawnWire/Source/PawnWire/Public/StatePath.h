// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
#include "GameplayTagContainer.h"

class UActorComponent;

// One reader for SUBJECT:PROPERTY.PATH, used by reads, listings, waits, checks and series.
// It reads reflected memory. It never calls a function, getter or Blueprint of the game.
namespace PawnWire
{
// Words that are never shown or read.
PAWNWIRE_API bool PrivateName(const FString& Name);
// Names that change all the time. Kept out of listings, readable when a path names them.
PAWNWIRE_API bool NoisyName(const FString& Name);

struct FStateSubject
{
    UObject* Object=nullptr;
    FString Reason;         // Why there is no object.
    bool Gone=false;        // A handle that named a live actor which is now destroyed.
    int32 Count=INDEX_NONE; // How many actors an actor(NAME) matched.
};
using FSubjectResolver=TFunction<FStateSubject(const FString& Subject)>;

// One object a path goes through, and its property that leads on or holds the value.
struct FStateLink
{
    UObject* Holder=nullptr;
    const FProperty* Property=nullptr;  // The top-level property. Null for a component looked at as a whole.
    bool Skipped=false;                 // A struct member below it is marked NotReplicated.
};

// pawn, pc, ps, gs, gm, gi and actor(NAME). False for any other subject, such as a handle of the caller's.
PAWNWIRE_API bool ResolveWorldSubject(UWorld& World,APlayerController* PC,const FString& Subject,FStateSubject& Out);

enum class EStateType : uint8 { Bool, Integer, Number, Name, Text };

struct FStateValue
{
    FString Reason;          // Empty when a value was read.
    EStateType Type=EStateType::Bool;
    bool Bool=false;
    double Number=0;
    FString Text;
    bool Available() const { return Reason.IsEmpty(); }
    // A float shows the digits it really has.
    PAWNWIRE_API TSharedPtr<FJsonValue> Json() const;
};

class PAWNWIRE_API FStatePath
{
public:
    // Parse and resolve once. Empty on success, else the reason, and Help receives what explains it.
    FString Compile(const FString& Path,const FSubjectResolver& Resolve,const FObject& Help);
    // Compile in two steps, for a path whose object is found later or on several machines.
    // Parse checks the text alone. Bind takes the object, and optionally the component to use.
    FString Parse(const FString& Path);
    FString Bind(const FStateSubject& Found,const FObject& Help,UActorComponent* Use=nullptr);
    const FString& SubjectText() const { return Subject; }
    const FString& ComponentName() const { return Component; }
    bool IsExists() const { return Kind==EKind::Exists; }
    bool IsTag() const { return Kind==EKind::Tag; }
    // What the path goes through now, from its subject to the object that holds the value.
    TArray<FStateLink> Links();
    FStateValue Read();
    // The subject was an object and is gone. Such a value does not come back.
    bool Destroyed() const;
    // The subject or its component, null once it is gone.
    UObject* Object() { return Target(); }
    const FString& Text() const { return Source; }
    const FString& Class() const { return SubjectClass; }
    EStateType Type() const { return Leaf; }

private:
    enum class EKind : uint8 { Property, Attribute, Tag, Exists };
    // A property found once and kept. Compiling a Blueprint or a struct destroys its properties and
    // keeps the type object, so the count the engine raises then is compared as well as the type.
    struct FKept
    {
        const FProperty* Get(const UStruct* Type) const;    // Null when it has to be found again.
        void Set(const UStruct* Type,const FProperty* Found);
    private:
        TWeakObjectPtr<const UStruct> Searched, Declared;
        int32 SearchedCount=0, DeclaredCount=0;
        const FProperty* Property=nullptr;
    };
    struct FSegment
    {
        FString Name;
        int32 Index=INDEX_NONE;
        FKept Kept;
    };
    FString Source, Subject, Component, Member, SubjectClass;
    EKind Kind=EKind::Property;
    EStateType Leaf=EStateType::Bool;
    TArray<FSegment> Segments;
    bool Count=false;                          // Items.num
    TWeakObjectPtr<UObject> Root;
    TWeakObjectPtr<UActorComponent> Part;
    TWeakObjectPtr<UObject> Attributes;        // The attribute set that holds Member.
    FKept Attribute;
    FGameplayTag Tag;
    FObject Notes;    // Receives what Walk would explain, which a read on every tick does not use.

    UObject* Target();
    FString Walk(UObject* Object,FStateValue& Out,bool Compiling,const FObject& Help);
    FString ReadAttribute(UObject* Object,FStateValue& Out,const FObject& Help);
    FString ReadTag(UObject* Object,FStateValue& Out);
};

// A path compared with a value. Met, unmet, or unavailable with the value's reason.
struct PAWNWIRE_API FStateCondition
{
    FStatePath Path;
    FString Op, Expected;
    double Number=0;
    // Condition is {path, cmp, value}.
    FString Compile(const FObject& Condition,const FSubjectResolver& Resolve,const FObject& Help);
    // The same without a path: take {cmp, value}, then check them against the type a path turns out to have.
    FString Expect(const FObject& Condition);
    FString Check(EStateType Type);
    bool Match(const FStateValue& Value) const;
    FString Describe() const { return Path.Text()+Op+Expected; }
};

// One readable value, or one object reference, whose name holds a searched text.
struct FStateMatch
{
    FString Path;                   // Without the subject, such as :Health or /Hinge:RelativeLocation.X.
    const TCHAR* Type=nullptr;      // Null for a reference, which names a class instead of a value.
    TSharedPtr<FJsonValue> Value;
    FString Class;
    bool Own=false;                 // Declared by the project or a plugin.
    bool Word=false;                // The text begins a word of the name.
};
struct FStateMatches
{
    TArray<FStateMatch> Rows, References;    // Rows of the project come before those of the engine.
    bool Truncated=false;                    // Time ran out before all of its components were looked at.
};

// Searches the objects in order, with their components and ability attributes, and returns one entry for
// each one searched. Deadline, in FPlatformTime seconds, is checked between objects and between components.
// Which of a class's properties match is worked out once, and nothing is kept after the call.
constexpr double MaxSearchSeconds=.025;    // How long one search may take from the game.
PAWNWIRE_API TArray<FStateMatches> SearchState(const FString& Match,TConstArrayView<UObject*> Objects,double Deadline);
// When a name has the text at the start of a word, drops the matches that only have it inside one, and
// returns how many those were. When none does, keeps everything.
PAWNWIRE_API int32 PreferWords(TArray<FStateMatches>& Found);
// The reply row of a match, {path,type,value} or {path,class}, with the subject in its path.
PAWNWIRE_API TSharedPtr<FJsonValue> MatchRow(const FStateMatch& Match,const FString& Subject);

// Readable properties of an object and its components whose path contains Match, each as a path.
PAWNWIRE_API FObject ListState(UObject& Object,const FString& Subject,const FString& Match,bool All);
}
