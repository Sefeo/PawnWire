// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "Blueprint/IUserObjectListEntry.h"
#include "Blueprint/UserWidget.h"
#include "Types/SlateEnums.h"
#include "MenuTypes.generated.h"

class APlayerController;

// A menu whose widgets MenuFixture.inl builds at run time, so that no asset is needed.
UCLASS(Transient, NotBlueprintable)
class UPawnWireMenuWidget final : public UUserWidget
{
    GENERATED_BODY()
public:
    UPROPERTY() TArray<TObjectPtr<UObject>> Handlers;
};

// One handler per control, because a dynamic delegate does not say who called it.
UCLASS(Transient)
class UPawnWireMenuPress final : public UObject
{
    GENERATED_BODY()
public:
    FString Name;
    TWeakObjectPtr<APlayerController> Owner;
    UFUNCTION() void Press();
    UFUNCTION() void Checked(bool bChecked);
    UFUNCTION() void Committed(const FText& Text,ETextCommit::Type How);
};

// One row of the list view in MenuFixture's second menu. The list makes and reuses these itself.
UCLASS(Transient)
class UPawnWireMenuEntry : public UUserWidget, public IUserObjectListEntry
{
    GENERATED_BODY()
public:
    TWeakObjectPtr<UPawnWireMenuPress> Item;
    UFUNCTION() void Press();
    virtual bool Initialize() override;
protected:
    virtual void NativeOnListItemObjectSet(UObject* ListItemObject) override;
};
