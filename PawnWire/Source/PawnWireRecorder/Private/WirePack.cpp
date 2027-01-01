// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Sealed history in memory. Object handles, padding, shared pointers and string allocations never go into the stream.
#include "WireClip.h"
#include "Misc/Compression.h"
#include "Misc/Crc.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/MemoryReader.h"
#include "Serialization/MemoryWriter.h"

namespace PawnWire
{
// A field added to FObservation goes into one of these lists, or packed history loses it.
template<class Visit>
static void Columns(Visit Field)
{
    Field(&FObservation::Time); Field(&FObservation::Sim); Field(&FObservation::Last);
    Field(&FObservation::Tick); Field(&FObservation::Seq); Field(&FObservation::Count);
    Field(&FObservation::Position); Field(&FObservation::Velocity);
    Field(&FObservation::Eye); Field(&FObservation::Look); Field(&FObservation::Fov);
    Field(&FObservation::Grounded); Field(&FObservation::HasGround);
    Field(&FObservation::HasVelocity); Field(&FObservation::PadAxis); Field(&FObservation::View);
}

static constexpr FName FObservation::* NameFields[]={
    &FObservation::Track,&FObservation::Kind,&FObservation::Source,
    &FObservation::Action,&FObservation::PeerWorld,&FObservation::Role
};

static constexpr int32 MaxRawSize=16*1024*1024, MaxRows=4096;

// JSON cannot carry a number which is not finite. Cleaned takes such fields out before a block is packed or written.
bool Finite(const TSharedPtr<FJsonValue>& Value)
{
    if (!Value) return true;
    if (Value->Type==EJson::Number) return FMath::IsFinite(Value->AsNumber());
    if (Value->Type==EJson::Object) return !Value->AsObject() || Finite(*Value->AsObject());
    if (Value->Type==EJson::Array)
        for (const auto& Item:Value->AsArray()) if (!Finite(Item)) return false;
    return true;
}
bool Finite(const FJsonObject& Object)
{
    for (const auto& Field:Object.Values) if (!Finite(Field.Value)) return false;
    return true;
}

FData Cleaned(const FData& Detail)
{
    if (!Detail || Finite(*Detail)) return Detail;
    // Rows of other blocks may share the object, so it is not changed.
    auto Copy=MakeShared<FJsonObject>();
    TArray<TSharedPtr<FJsonValue>> Lost;
    for (const auto& Field:Detail->Values)
    {
        const FString Name(*Field.Key);
        if (Finite(Field.Value)) Copy->SetField(Name,Field.Value);
        else Lost.Add(MakeShared<FJsonValueString>(TEXT("data.")+Name));
    }
    Copy->SetArrayField(LostKey,Lost);
    return Copy;
}

uint32 FPackedRows::Integrity() const
{
    uint32 Crc=FCrc::MemCrc32(&RawSize,sizeof(RawSize));
    for (FName Name:Names)
    {
        const uint32 Id[]={Name.GetDisplayIndex().ToUnstableInt(),uint32(Name.GetNumber())};
        Crc=FCrc::MemCrc32(Id,sizeof(Id),Crc);
    }
    return FCrc::MemCrc32(Bytes.GetData(),Bytes.Num(),Crc);
}

bool PackRows(const TArray<FObservation>& Rows,FPackedRows& Out)
{
    Out=FPackedRows();
    if (Rows.Num()>MaxRows) return false;
    TArray<uint8> Raw;
    FMemoryWriter Ar(Raw);
    int32 Count=Rows.Num();
    Ar << Count;
    Columns([&](auto Field){
        for (const auto& Row:Rows)
        {
            auto Value=Row.*Field;
            Ar.Serialize(&Value,sizeof(Value));
        }
    });
    // FName comparison ignores case. Preserve the display spelling as well.
    TMap<TPair<FNameEntryId,int32>,int32> Indices;
    for (auto Field:NameFields)
        for (const auto& Row:Rows)
        {
            const FName Name=Row.*Field;
            const TPair<FNameEntryId,int32> Spelling(Name.GetDisplayIndex(),Name.GetNumber());
            const int32* Found=Indices.Find(Spelling);
            int32 Index=Found ? *Found : Indices.Add(Spelling,Out.Names.Add(Name));
            Ar << Index;
        }
    FString Text;
    for (const auto& Row:Rows)
    {
        FString Guid=Row.ReplicaGuid;
        Ar << Guid;
        Text.Reset();
        if (Row.Detail)
        {
            if (!Finite(*Row.Detail)) return false;
            auto Writer=TJsonWriterFactory<TCHAR,TCondensedJsonPrintPolicy<TCHAR>>::Create(&Text);
            if (!FJsonSerializer::Serialize(Row.Detail.ToSharedRef(),Writer)) return false;
        }
        FTCHARToUTF8 Utf8(*Text);
        int32 Size=Utf8.Length();
        Ar << Size;
        if (Size) Ar.Serialize(const_cast<ANSICHAR*>(reinterpret_cast<const ANSICHAR*>(Utf8.Get())),Size);
        if (Raw.Num()>MaxRawSize) return false;
    }
    int32 Size=FCompression::CompressMemoryBound(NAME_Zlib,Raw.Num(),COMPRESS_BiasSpeed);
    if (Ar.IsError() || Size<=0) return false;
    Out.Bytes.SetNumUninitialized(Size);
    if (!FCompression::CompressMemory(NAME_Zlib,Out.Bytes.GetData(),Size,Raw.GetData(),Raw.Num(),COMPRESS_BiasSpeed))
        return false;
    Out.Bytes.SetNum(Size);
    Out.Bytes.Shrink();
    Out.Names.Shrink();
    Out.RawSize=Raw.Num();
    Out.Checksum=Out.Integrity();
    return true;
}

bool UnpackRows(const FPackedRows& Packed,TArray<FObservation>& Rows)
{
    if (Packed.RawSize<4 || Packed.RawSize>MaxRawSize || Packed.Bytes.IsEmpty() ||
        Packed.Integrity()!=Packed.Checksum) return false;
    TArray<uint8> Raw;
    Raw.SetNumUninitialized(Packed.RawSize);
    if (!FCompression::UncompressMemory(NAME_Zlib,Raw.GetData(),Raw.Num(),Packed.Bytes.GetData(),Packed.Bytes.Num()))
        return false;
    FMemoryReader Ar(Raw);
    int32 Count=0;
    Ar << Count;
    if (Count<0 || Count>MaxRows || Count>Raw.Num()/128) return false;
    TArray<FObservation> Restored;
    Restored.SetNum(Count);
    Columns([&](auto Field){
        for (auto& Row:Restored) Ar.Serialize(&(Row.*Field),sizeof(Row.*Field));
    });
    for (auto Field:NameFields)
        for (auto& Row:Restored)
        {
            int32 Index=-1;
            Ar << Index;
            if (!Packed.Names.IsValidIndex(Index)) return false;
            Row.*Field=Packed.Names[Index];
        }
    for (auto& Row:Restored)
    {
        int32 Size=0;
        Ar << Row.ReplicaGuid << Size;
        if (Ar.IsError() || Size<0 || Size>Ar.TotalSize()-Ar.Tell()) return false;
        if (!Size) continue;
        FUTF8ToTCHAR Text(reinterpret_cast<const ANSICHAR*>(Raw.GetData()+Ar.Tell()),Size);
        auto Reader=TJsonReaderFactory<>::Create(FString(Text.Length(),Text.Get()));
        // Numbers keep their exact text, so that a packed block and a raw one write the same bytes.
        if (!FJsonSerializer::Deserialize(Reader,Row.Detail,FJsonSerializer::EFlags::StoreNumbersAsStrings)) return false;
        Ar.Seek(Ar.Tell()+Size);
    }
    if (Ar.IsError() || !Ar.AtEnd()) return false;
    Rows=MoveTemp(Restored);
    return true;
}
}
