// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "LiveUI.h"
#include "WireObservation.h"
#include "Blueprint/UserWidget.h"
#include "Blueprint/WidgetTree.h"
#include "Components/Button.h"
#include "Components/CheckBox.h"
#include "Components/ComboBoxKey.h"
#include "Components/ComboBoxString.h"
#include "Components/EditableText.h"
#include "Components/EditableTextBox.h"
#include "Components/ListViewBase.h"
#include "Components/MultiLineEditableText.h"
#include "Components/MultiLineEditableTextBox.h"
#include "Components/ScrollBox.h"
#include "Components/Slider.h"
#include "Components/TextBlock.h"
#include "Engine/Console.h"
#include "Framework/Application/SlateApplication.h"
#include "GameFramework/PlayerController.h"
#include "InputCoreTypes.h"
#include "Misc/ScopeExit.h"
#include "Layout/ArrangedChildren.h"
#include "Misc/App.h"
#include "Policies/CondensedJsonPrintPolicy.h"
#include "Serialization/JsonSerializer.h"
#include "Types/ReflectionMetadata.h"
#include "Widgets/Input/SCheckBox.h"
#include "Widgets/Input/SEditableText.h"
#include "Widgets/Input/SSlider.h"
#include "Widgets/Layout/SScrollBox.h"
#include "Widgets/SViewport.h"
#include "Widgets/Text/SMultiLineEditableText.h"

namespace PawnWire
{
namespace
{
UObject* WidgetSource(const SWidget& Widget)
{
#if UE_VERSION_OLDER_THAN(5, 8, 0)
    const auto Data=Widget.GetMetaData<FReflectionMetaData>();
    return Data ? Data->SourceObject.Get() : nullptr;
#else
    return FReflectionMetaData::GetWidgetSourceObject(Widget);
#endif
}

constexpr int32 Listed=128, Scanned=256;
// A reply holds 65,536 bytes. The listed rows leave room for the rest of it.
constexpr int32 RowBytes=56000;

// One interactive widget, as it stands now.
struct FItem
{
    TSharedPtr<SWidget> Widget;
    TSharedPtr<SWidget> Box;                  // The nearest scrolling area around it.
    UObject* Source=nullptr;
    FString Id, Kind, Label, Name, Scroll;
    FVector2D Point=FVector2D::ZeroVector;    // Desktop, the middle of the visible part.
    FSlateRect Rect;                          // Desktop, the whole widget.
    bool Enabled=true, Offscreen=false, Painted=true, Covered=false, Focused=false;
};

bool Editable(const SWidget& W)
{
    const FName Type=W.GetType();
    return Type==TEXT("SEditableText") || Type==TEXT("SMultiLineEditableText") ||
        Type==TEXT("SEditableTextBox") || Type==TEXT("SMultiLineEditableTextBox");
}

// UMG first, because a game's own Slate class matches no type name. CommonUI buttons are UButton.
FString KindOf(const SWidget& W,const UObject* Source)
{
    if (Source)
    {
        if (Source->IsA<UButton>()) return TEXT("button");
        if (Source->IsA<UCheckBox>()) return TEXT("checkbox");
        if (Source->IsA<USlider>()) return TEXT("slider");
        if (Source->IsA<UEditableText>() || Source->IsA<UEditableTextBox>() ||
            Source->IsA<UMultiLineEditableText>() || Source->IsA<UMultiLineEditableTextBox>()) return TEXT("text");
        if (Source->IsA<UScrollBox>() || Source->IsA<UListViewBase>()) return TEXT("scroll");
        if (Source->IsA<UComboBoxString>() || Source->IsA<UComboBoxKey>()) return TEXT("combo");
    }
    const FName Type=W.GetType();
    if (Type==TEXT("SButton") || Type==TEXT("SCommonButton")) return TEXT("button");
    if (Type==TEXT("SCheckBox")) return TEXT("checkbox");
    if (Type==TEXT("SSlider")) return TEXT("slider");
    if (Editable(W)) return TEXT("text");
    if (Type==TEXT("SScrollBox")) return TEXT("scroll");
    const FString Name=Type.ToString();
    if (Name.StartsWith(TEXT("SListView")) || Name.StartsWith(TEXT("STileView")) ||
        Name.StartsWith(TEXT("STreeView"))) return TEXT("scroll");
    if (Name.StartsWith(TEXT("SComboBox"))) return TEXT("combo");
    return {};
}

// The text inside a widget. Editable fields are left out: their contents are never returned.
void Text(const TSharedRef<SWidget>& W,FString& Out,int Depth)
{
    if (Out.Len()>=80 || Depth>24 || !W->GetVisibility().IsVisible() || W->GetRenderOpacity()<=0) return;
    FString Own;
    if (const auto* Block=Cast<UTextBlock>(WidgetSource(*W)))
        Own=Block->GetText().ToString();
    else if (W->GetType()==TEXT("STextBlock")) Own=StaticCastSharedRef<STextBlock>(W)->GetText().ToString();
    else if (W->GetType()==TEXT("SRichTextBlock")) Own=StaticCastSharedRef<SRichTextBlock>(W)->GetText().ToString();
    Own.TrimStartAndEndInline();
    if (!Own.IsEmpty())
    {
        if (!Out.IsEmpty()) Out+=TEXT(" ");
        Out+=Own;
        return;
    }
    if (Editable(*W)) return;
    auto* Children=W->GetChildren();
    for (int I=0; Children && I<Children->Num(); ++I) Text(Children->GetChildAt(I),Out,Depth+1);
}

// The widget's name in the designer. A button that is all of its own widget takes that widget's name.
FString NameOf(const UObject* Source)
{
    const auto* Widget=Cast<UWidget>(Source);
    if (!Widget) return {};
    if (const auto* Tree=Cast<UWidgetTree>(Widget->GetOuter()))
        if (Tree->RootWidget==Widget)
            if (const auto* Owner=Cast<UUserWidget>(Tree->GetOuter())) return Owner->GetName().Left(64);
    return Widget->GetName().Left(64);
}

FSlateRect Overlap(const FSlateRect& A,const FSlateRect& B)
{
    return FSlateRect(FMath::Max(A.Left,B.Left),FMath::Max(A.Top,B.Top),
        FMath::Min(A.Right,B.Right),FMath::Min(A.Bottom,B.Bottom));
}

// Set while one player's window is acted on, so that another window over it is not hit instead.
TSharedPtr<SWindow> OnlyWindow;
struct FOwnWindow
{
    TGuardValue<TSharedPtr<SWindow>> Guard;
    FOwnWindow(UGameViewportClient* V,bool Own) : Guard(OnlyWindow,Own && V ? V->GetWindow() : TSharedPtr<SWindow>()) {}
};

FWidgetPath Under(const FVector2D& Point)
{
    auto& App=FSlateApplication::Get();
    TArray<TSharedRef<SWindow>> Windows;
    if (OnlyWindow) Windows.Add(OnlyWindow.ToSharedRef());
    else Windows=App.GetInteractiveTopLevelWindows();
    return App.LocateWindowUnderMouse(Point,Windows);
}

// Lays the tree out as it is now. Cached geometry is stale for anything scrolled out of view.
struct FScan
{
    TArray<FItem> Items;
    TSharedPtr<SWidget> Layer;
    int32 Budget=4096;
    bool Truncated=false;

    void Walk(const TSharedRef<SWidget>& W,const FGeometry& Geometry,const FSlateRect& Clip,bool Enabled,
        const FString& Scroll,const TSharedPtr<SWidget>& Around,int Depth)
    {
        if (--Budget<0 || Depth>64 || Items.Num()>=Scanned) { Truncated=true; return; }
        if (W->GetRenderOpacity()<=0) return;
        Enabled&=W->IsEnabled();
        UObject* Source=WidgetSource(*W);
        const FString Kind=KindOf(*W,Source);
        FSlateRect Inner=Clip;
        FString Area=Scroll;
        TSharedPtr<SWidget> Box=Around;
        const FSlateRect Rect=Geometry.GetRenderBoundingRect();
        if (!Kind.IsEmpty())
        {
            FItem& Item=Items.AddDefaulted_GetRef();
            Item.Widget=W;
            Item.Source=Source;
            Item.Kind=Kind;
            Item.Name=NameOf(Source);
            Item.Scroll=Scroll;
            Item.Box=Around;
            Item.Enabled=Enabled;
            // CommonUI turns a button off without disabling its widget.
            if (Source && Source->IsA<UButton>())
                if (const auto* Flag=FindFProperty<FBoolProperty>(Source->GetClass(),TEXT("bInteractionEnabled")))
                    Item.Enabled&=Flag->GetPropertyValue_InContainer(Source);
            if (Kind==TEXT("button") || Kind==TEXT("checkbox") || Kind==TEXT("combo"))
            {
                Text(W,Item.Label,0);
                Item.Label.LeftInline(80);
            }
            Item.Rect=Rect;
            const FSlateRect Seen=Overlap(Rect,Clip);
            const bool Sized=Geometry.GetLocalSize().GetMin()>0;
            Item.Offscreen=Sized && (Seen.Right-Seen.Left<1 || Seen.Bottom-Seen.Top<1);
            Item.Painted=Sized && W->GetCachedGeometry().GetLocalSize().GetMin()>0;
            Item.Point=(Item.Offscreen ? Rect.GetCenter() : Seen.GetCenter());
            Item.Focused=W->HasUserFocus(0).IsSet() || W->HasUserFocusedDescendants(0);
            if (Kind!=TEXT("scroll")) return;
            Area=Item.Name.IsEmpty() ? Item.Kind : Item.Name;
            Box=W;
        }
        if (W->GetClipping()!=EWidgetClipping::Inherit || Kind==TEXT("scroll")) Inner=Overlap(Clip,Rect);
        FArrangedChildren Children(EVisibility::Visible);
        W->ArrangeChildren(Geometry,Children);
        for (int I=0; I<Children.Num(); ++I)
            Walk(Children[I].Widget,Children[I].Geometry,Inner,Enabled,Area,Box,Depth+1);
    }

    // False when the viewport has not been painted, as without rendering.
    bool Run(UGameViewportClient* V)
    {
        if (!FSlateApplication::IsInitialized()) return false;
        Layer=GameLayerWidget(V);
        if (!Layer) return false;
        const auto& Base=Layer->GetCachedGeometry();
        if (Base.GetLocalSize().GetMin()<=0) return false;
        Walk(Layer.ToSharedRef(),Base,Base.GetRenderBoundingRect(),true,FString(),nullptr,0);
        // Only a hit test tells whether something lies over a widget.
        for (auto& Item:Items)
            if (Item.Enabled && Item.Painted && !Item.Offscreen)
            {
                const auto Path=Under(Item.Point);
                Item.Covered=!Path.IsValid() || !Path.ContainsWidget(Item.Widget.Get());
            }
        return true;
    }

    FItem* Find(const TSharedPtr<SWidget>& W)
    {
        return Items.FindByPredicate([&W](const FItem& Item){ return Item.Widget==W; });
    }
};

TSharedPtr<SWidget> Inner(const TSharedRef<SWidget>& W,int Depth=0)
{
    const FName Type=W->GetType();
    if (Type==TEXT("SEditableText") || Type==TEXT("SMultiLineEditableText")) return W;
    auto* Children=W->GetChildren();
    for (int I=0; Depth<16 && Children && I<Children->Num(); ++I)
        if (auto Found=Inner(Children->GetChildAt(I),Depth+1)) return Found;
    return {};
}

FString Contents(const SWidget& Field)
{
    if (Field.GetType()==TEXT("SEditableText")) return static_cast<const SEditableText&>(Field).GetText().ToString();
    return static_cast<const SMultiLineEditableText&>(Field).GetPlainText().ToString();
}

bool Password(const FItem& Item)
{
    if (const auto* Line=Cast<UEditableText>(Item.Source)) { if (Line->GetIsPassword()) return true; }
    if (const auto* Box=Cast<UEditableTextBox>(Item.Source)) { if (Box->GetIsPassword()) return true; }
    const auto Field=Inner(Item.Widget.ToSharedRef());
    return Field && Field->GetType()==TEXT("SEditableText") &&
        StaticCastSharedPtr<SEditableText>(Field)->IsTextPassword();
}

// What a widget holds. Text fields say only whether they are empty.
void Holds(const FItem& Item,const FObject& Row,bool Private)
{
    if (Item.Kind==TEXT("checkbox"))
    {
        if (const auto* Box=Cast<UCheckBox>(Item.Source))
            Row->SetBoolField(TEXT("checked"),Box->GetCheckedState()==ECheckBoxState::Checked);
        else if (Item.Widget->GetType()==TEXT("SCheckBox"))
            Row->SetBoolField(TEXT("checked"),StaticCastSharedPtr<SCheckBox>(Item.Widget)->IsChecked());
    }
    else if (Item.Kind==TEXT("slider"))
    {
        TOptional<float> Value;
        if (const auto* Slider=Cast<USlider>(Item.Source)) Value=Slider->GetValue();
        else if (Item.Widget->GetType()==TEXT("SSlider")) Value=StaticCastSharedPtr<SSlider>(Item.Widget)->GetValue();
        if (Value.IsSet()) Row->SetNumberField(TEXT("value"),FMath::RoundToDouble(*Value*1000)/1000);
    }
    else if (Item.Kind==TEXT("text"))
    {
        const bool Secret=Password(Item);
        if (Secret) Row->SetBoolField(TEXT("password"),true);
        if (const auto Field=Inner(Item.Widget.ToSharedRef()))
            Row->SetBoolField(TEXT("empty"),Contents(*Field).IsEmpty());
    }
    else if (Item.Kind==TEXT("scroll"))
    {
        float Offset=0, End=0;
        if (const auto* Box=Cast<UScrollBox>(Item.Source))
        { Offset=Box->GetScrollOffset(); End=Box->GetScrollOffsetOfEnd(); }
        else if (Item.Widget->GetType()==TEXT("SScrollBox"))
        {
            const auto Slate=StaticCastSharedPtr<SScrollBox>(Item.Widget);
            Offset=Slate->GetScrollOffset();
            End=Slate->GetScrollOffsetOfEnd();
        }
        if (End>0) Row->SetNumberField(TEXT("value"),FMath::RoundToDouble(FMath::Clamp(Offset/End,0.f,1.f)*100)/100);
    }
    else if (Item.Kind==TEXT("combo") && !Private)
    {
        if (const auto* Combo=Cast<UComboBoxString>(Item.Source))
            Row->SetStringField(TEXT("value"),Combo->GetSelectedOption().Left(80));
    }
}

FObject Json(const FScan& Scan,const FItem& Item,bool Private)
{
    auto Row=MakeShared<FJsonObject>();
    if (!Item.Id.IsEmpty()) Row->SetStringField(TEXT("id"),Item.Id);
    Row->SetStringField(TEXT("kind"),Item.Kind);
    if (!Item.Label.IsEmpty() && (!Private || Item.Kind==TEXT("button"))) Row->SetStringField(TEXT("label"),Item.Label);
    if (!Item.Name.IsEmpty()) Row->SetStringField(TEXT("name"),Item.Name);
    Row->SetBoolField(TEXT("enabled"),Item.Enabled);
    if (Item.Offscreen)
    {
        Row->SetBoolField(TEXT("offscreen"),true);
        if (!Item.Scroll.IsEmpty()) Row->SetStringField(TEXT("scroll"),Item.Scroll);
    }
    else if (!Item.Painted) Row->SetBoolField(TEXT("not_painted"),true);
    else
    {
        const auto& Base=Scan.Layer->GetCachedGeometry();
        const FVector2D Pos=Base.AbsoluteToLocal(Item.Point);
        Row->SetNumberField(TEXT("x"),FMath::RoundToInt(Pos.X));
        Row->SetNumberField(TEXT("y"),FMath::RoundToInt(Pos.Y));
    }
    if (Item.Covered) Row->SetBoolField(TEXT("covered"),true);
    if (Item.Focused) Row->SetBoolField(TEXT("focused"),true);
    Holds(Item,Row,Private);
    return Row;
}

// What a row takes of a reply, with the comma after it.
int32 Utf8Size(const FObject& Row)
{
    FString Out;
    const auto Writer=TJsonWriterFactory<TCHAR,TCondensedJsonPrintPolicy<TCHAR>>::Create(&Out);
    FJsonSerializer::Serialize(Row.ToSharedRef(),Writer);
    return FTCHARToUTF8(*Out).Length()+1;
}

bool InGame(UGameViewportClient* V,const TSharedPtr<SWidget>& W)
{
    FWidgetPath Path;
    return W && FSlateApplication::Get().GeneratePathToWidgetUnchecked(W.ToSharedRef(),Path) &&
        Path.ContainsWidget(V->GetGameViewportWidget().Get());
}

// Why the UI cannot be touched now. Empty when it can. One place, for every action.
FString Refuse(UGameViewportClient* V)
{
    if (!FSlateApplication::IsInitialized() || !GameLayerWidget(V) || !V->GetGameViewportWidget())
        return TEXT("ui_unavailable");
    if (V->ViewportConsole && V->ViewportConsole->ConsoleActive()) return TEXT("private_input");
    auto& App=FSlateApplication::Get();
    // Someone is typing in the editor. Their next letters must not go into a menu.
    const auto Focus=App.GetKeyboardFocusedWidget();
    if (App.GetActiveModalWindow() || (Focus && Editable(*Focus) && !InGame(V,Focus))) return TEXT("user_busy");
    return {};
}

// A button is down, or something other than the game viewport holds the mouse.
bool PointerBusy(UGameViewportClient* V)
{
    auto& App=FSlateApplication::Get();
    return (!V->GetGameViewportWidget()->HasMouseCapture() && App.HasAnyMouseCaptor()) || App.GetPressedMouseButtons().Num();
}

// The game viewport holds the mouse during play. It is let go for one action and handed back.
struct FPointerLoan
{
    UGameViewportClient* V;
    APlayerController* PC;
    bool Held=false;
    FString Take()
    {
        auto& App=FSlateApplication::Get();
        if (PointerBusy(V)) return TEXT("pointer_busy");
        Held=V->GetGameViewportWidget()->HasMouseCapture();
        if (Held) App.ReleaseAllPointerCapture();
        return {};
    }
    ~FPointerLoan()
    {
        // A visible cursor means that the game now wants the mouse free, as for a menu that just opened.
        if (!Held || !PC || PC->bShowMouseCursor) return;
        auto& App=FSlateApplication::Get();
        const auto View=V->GetGameViewportWidget();
        FWidgetPath Path;
        if (View && App.GeneratePathToWidgetUnchecked(View.ToSharedRef(),Path))
            App.ProcessExternalReply(Path,FReply::Handled().CaptureMouse(View.ToSharedRef()));
    }
};

// What lies under the pointer is checked last, right before anything is sent.
FString Hit(UGameViewportClient* V,const FItem& Item,const FVector2D& Point,FWidgetPath& Path)
{
    const auto Root=GameLayerWidget(V);
    if (!Root) return TEXT("ui_unavailable");
    Path=Under(Point);
    if (!Path.IsValid() || !Path.ContainsWidget(Root.Get())) return TEXT("outside_viewport");
    if (!Path.ContainsWidget(Item.Widget.Get())) return TEXT("blocked_widget");
    for (int I=0; I<Path.Widgets.Num(); ++I)
        if (!Path.Widgets[I].Widget->IsEnabled()) return TEXT("disabled_widget");
    return {};
}

FString NotReady(const FItem& Item)
{
    if (!Item.Enabled) return TEXT("disabled_widget");
    if (Item.Offscreen) return TEXT("scrolled_out");
    if (!Item.Painted) return TEXT("not_painted");
    return {};
}

FObject Refused(const FString& Reason,const FItem& Item)
{
    auto R=Status(Reason);
    if (Reason==TEXT("scrolled_out") && !Item.Scroll.IsEmpty()) R->SetStringField(TEXT("scroll"),Item.Scroll);
    return R;
}

// Asks the box around a scrolled-out widget to show it, which happens when the box is next laid out.
// False when that box cannot be asked, as when something lies over it.
bool BringIntoView(FScan& Scan,const FItem& Item)
{
    const FItem* Box=Item.Box ? Scan.Find(Item.Box) : nullptr;
    if (!Box || Box->Widget->GetType()!=TEXT("SScrollBox") || !NotReady(*Box).IsEmpty() || Box->Covered) return false;
    StaticCastSharedPtr<SScrollBox>(Box->Widget)->ScrollDescendantIntoView(Item.Widget,false);
    return true;
}

// An id from the last listing, or else the one enabled widget with this label or name.
// Null when Out is set, else the reply that refuses.
FObject Resolve(FLiveUI& UI,UGameViewportClient* V,const FString& Target,const TSet<FString>& Kinds,bool Private,
    FScan& Scan,FItem& Out)
{
    if (Target.IsEmpty() || Target.Len()>80) return Status(TEXT("invalid_widget"));
    if (!Scan.Run(V)) return Status(TEXT("ui_unavailable"));
    if (const auto* Known=UI.Widgets.Find(Target))
    {
        const auto Widget=Known->Pin();
        const FItem* Item=Widget ? Scan.Find(Widget) : nullptr;
        if (!Item) return Status(TEXT("stale_widget"));
        Out=*Item;
        Out.Id=Target;
        return {};
    }
    TArray<int32> All, Fit, Enabled;
    for (int32 I=0; I<Scan.Items.Num(); ++I)
    {
        const FItem& Item=Scan.Items[I];
        if (!Item.Label.Equals(Target,ESearchCase::IgnoreCase) && !Item.Name.Equals(Target,ESearchCase::IgnoreCase))
            continue;
        All.Add(I);
        if (Kinds.Contains(Item.Kind)) { Fit.Add(I); if (Item.Enabled) Enabled.Add(I); }
    }
    if (All.IsEmpty())
    {
        const bool Id=Target.Len()>1 && Target[0]=='u' && Target.Mid(1).IsNumeric();
        return Status(Id ? TEXT("stale_widget") : TEXT("no_widget"));
    }
    // The wrong kind is the caller's to explain.
    if (Fit.IsEmpty()) { Out=Scan.Items[All[0]]; return {}; }
    if (Enabled.IsEmpty()) return Status(TEXT("disabled_widget"));
    if (Enabled.Num()==1) { Out=Scan.Items[Enabled[0]]; return {}; }
    auto R=Status(TEXT("ambiguous_widget"));
    FValues Matches;
    UI.Widgets.Reset();
    for (int32 I:Enabled)
    {
        FItem& Item=Scan.Items[I];
        Item.Id=FString::Printf(TEXT("u%lld"),++UI.Serial);
        UI.Widgets.Add(Item.Id,Item.Widget);
        if (Matches.Num()<8) Matches.Add(MakeShared<FJsonValueObject>(Json(Scan,Item,Private)));
    }
    R->SetArrayField(TEXT("matches"),Matches);
    return R;
}

FObject Type(FLiveUI& UI,UGameViewportClient* V,const FObject& Q,TWeakPtr<SWidget>& Acted,bool Private)
{
    FString Value;
    bool Commit=false;
    if (!Q->TryGetStringField(TEXT("text"),Value) || Value.Len()>128) return Status(TEXT("invalid_text"));
    for (const TCHAR C:Value) if (C<32 || C==127) return Status(TEXT("invalid_text"));
    Q->TryGetBoolField(TEXT("commit"),Commit);
    if (const FString Reason=Refuse(V); !Reason.IsEmpty()) return Status(Reason);
    FScan Scan;
    FItem Item;
    if (auto R=Resolve(UI,V,Field(Q,TEXT("widget")),{TEXT("text")},Private,Scan,Item)) return R;
    if (Item.Kind!=TEXT("text")) return Status(TEXT("not_a_text_field"));
    if (Password(Item)) return Status(TEXT("password_field"));
    if (const FString Reason=NotReady(Item); !Reason.IsEmpty()) return Refused(Reason,Item);
    const auto Field=Inner(Item.Widget.ToSharedRef());
    if (!Field) return Status(TEXT("unsupported_widget"));
    const bool Single=Field->GetType()==TEXT("SEditableText");
    if (Single ? StaticCastSharedPtr<SEditableText>(Field)->IsTextReadOnly()
               : StaticCastSharedPtr<SMultiLineEditableText>(Field)->IsTextReadOnly())
        return Status(TEXT("read_only_field"));
    FWidgetPath Path;
    if (const FString Reason=Hit(V,Item,Item.Point,Path); !Reason.IsEmpty()) return Status(Reason);

    // Focus, replace, send and give the focus back within this one call, so no field stays focused.
    auto& App=FSlateApplication::Get();
    const auto Previous=App.GetUserFocusedWidget(0);
    const auto Return=[&](const TSharedPtr<SWidget>& Holder)
    {
        App.SetUserFocus(0,Holder && !Editable(*Holder) ? Holder : TSharedPtr<SWidget>(V->GetGameViewportWidget()));
    };
    App.SetUserFocus(0,Field);
    if (App.GetUserFocusedWidget(0)!=Field) { Return(Previous); return Status(TEXT("focus_failed")); }
    if (Single) StaticCastSharedPtr<SEditableText>(Field)->SelectAllText();
    else StaticCastSharedPtr<SMultiLineEditableText>(Field)->SelectAllText();
    // Backspace over the selection empties the field.
    for (const TCHAR C:Value.IsEmpty() ? FString(TEXT("\b")) : Value)
        App.ProcessKeyCharEvent(FCharacterEvent(C,FModifierKeysState(),0,false));
    if (Commit)
    {
        const FKeyEvent Enter(EKeys::Enter,FModifierKeysState(),0,false,13,13);
        App.ProcessKeyDownEvent(Enter);
        App.ProcessKeyUpEvent(Enter);
    }
    const int32 Length=Contents(*Field).Len();
    // A game that moved the focus on keeps it, unless it is another field that would block every command.
    const auto Now=App.GetUserFocusedWidget(0);
    if (!Now || Editable(*Now)) Return(Previous);
    Acted=Item.Widget;
    auto R=Status(TEXT("delivered"));
    R->SetNumberField(TEXT("length"),Length);
    R->SetBoolField(TEXT("committed"),Commit);
    return R;
}

FObject Scroll(FLiveUI& UI,UGameViewportClient* V,APlayerController* PC,const FObject& Q,TWeakPtr<SWidget>& Acted,bool Private)
{
    double Amount=0;
    if (!Q->TryGetNumberField(TEXT("amount"),Amount) || Amount!=int32(Amount) || Amount==0 || FMath::Abs(Amount)>50)
        return Status(TEXT("invalid_amount"));
    if (const FString Reason=Refuse(V); !Reason.IsEmpty()) return Status(Reason);
    FScan Scan;
    FItem Item;
    if (auto R=Resolve(UI,V,Field(Q,TEXT("widget")),{TEXT("scroll")},Private,Scan,Item)) return R;
    if (Item.Kind!=TEXT("scroll")) return Status(TEXT("not_scrollable"));
    if (const FString Reason=NotReady(Item); !Reason.IsEmpty()) return Refused(Reason,Item);
    FPointerLoan Loan{V,PC};
    if (const FString Reason=Loan.Take(); !Reason.IsEmpty()) return Status(Reason);
    FWidgetPath Path;
    if (const FString Reason=Hit(V,Item,Item.Point,Path); !Reason.IsEmpty()) return Status(Reason);
    auto& App=FSlateApplication::Get();
    const TSet<FKey> None;
    bool Handled=false;
    // Positive moves toward the end. The wheel's own sign is the opposite.
    for (int32 I=0; I<FMath::Abs(int32(Amount)); ++I)
        Handled|=App.RouteMouseWheelOrGestureEvent(Path,FPointerEvent(0,Item.Point,Item.Point,None,EKeys::Invalid,
            Amount>0 ? -1.f : 1.f,FModifierKeysState())).IsEventHandled();
    Acted=Item.Widget;
    auto R=Status(TEXT("delivered"));
    R->SetBoolField(TEXT("handled"),Handled);
    return R;
}

// Keys as a Slate menu receives them. Ordinary key goes to the game viewport and never reaches one.
FObject MenuKey(UGameViewportClient* V,const FString& Name)
{
    static const TMap<FString,FKey> Keys={
        {TEXT("Up"),EKeys::Up},{TEXT("Down"),EKeys::Down},{TEXT("Left"),EKeys::Left},{TEXT("Right"),EKeys::Right},
        {TEXT("Tab"),EKeys::Tab},{TEXT("Enter"),EKeys::Enter},{TEXT("Space"),EKeys::SpaceBar},
        {TEXT("SpaceBar"),EKeys::SpaceBar},
        {TEXT("Gamepad_DPad_Up"),EKeys::Gamepad_DPad_Up},{TEXT("Gamepad_DPad_Down"),EKeys::Gamepad_DPad_Down},
        {TEXT("Gamepad_DPad_Left"),EKeys::Gamepad_DPad_Left},{TEXT("Gamepad_DPad_Right"),EKeys::Gamepad_DPad_Right},
        {TEXT("Gamepad_FaceButton_Bottom"),EKeys::Gamepad_FaceButton_Bottom},
        {TEXT("Gamepad_FaceButton_Right"),EKeys::Gamepad_FaceButton_Right},
        {TEXT("Gamepad_FaceButton_Left"),EKeys::Gamepad_FaceButton_Left},
        {TEXT("Gamepad_FaceButton_Top"),EKeys::Gamepad_FaceButton_Top},
    };
    const FKey* Key=Keys.Find(Name);
    if (!Key) return Status(TEXT("unsupported_key"));
    if (const FString Reason=Refuse(V); !Reason.IsEmpty()) return Status(Reason);
    auto& App=FSlateApplication::Get();
    // Outside the game this would reach an editor panel.
    if (!InGame(V,App.GetUserFocusedWidget(0))) App.SetUserFocus(0,V->GetGameViewportWidget());
    if (!InGame(V,App.GetUserFocusedWidget(0))) return Status(TEXT("focus_failed"));
    const uint32 *KeyCode=nullptr, *CharCode=nullptr;
    FInputKeyManager::Get().GetCodesFromKey(*Key,KeyCode,CharCode);
    const FKeyEvent Event(*Key,FModifierKeysState(),0,false,CharCode ? *CharCode : 0,KeyCode ? *KeyCode : 0);
    const bool Down=App.ProcessKeyDownEvent(Event);
    const bool Up=App.ProcessKeyUpEvent(Event);
    auto R=Status(TEXT("delivered"));
    R->SetBoolField(TEXT("handled"),Down || Up);
    return R;
}
}

FObject FLiveUI::List(UGameViewportClient* V,bool Private)
{
    const FOwnWindow Window(V,OwnWindow);
    if (V && V->ViewportConsole && V->ViewportConsole->ConsoleActive()) return Status(TEXT("private_input"));
    FScan Scan;
    if (!Scan.Run(V)) return Status(TEXT("ui_unavailable"));
    Widgets.Reset();
    FValues Rows, Buttons;
    // Entries scrolled out of a long list give way to what is on screen, such as a Back button below it.
    TArray<FObject> Made;
    Made.SetNum(Scan.Items.Num());
    int32 Count=0, Bytes=0;
    for (const bool Offscreen:{false,true})
        for (int32 I=0; I<Scan.Items.Num(); ++I)
        {
            FItem& Item=Scan.Items[I];
            if (Item.Offscreen!=Offscreen) continue;
            if (Count==Listed) { Scan.Truncated=true; continue; }
            Item.Id=FString::Printf(TEXT("u%lld"),Serial+Scan.Items.Num());    // As long as any id given here.
            const auto Row=Json(Scan,Item,Private);
            const int32 Size=Utf8Size(Row);
            if (Bytes+Size>RowBytes) { Scan.Truncated=true; continue; }
            Bytes+=Size;
            ++Count;
            Made[I]=Row;
        }
    for (int32 I=0; I<Scan.Items.Num(); ++I)
    {
        const auto Row=Made[I];
        if (!Row) continue;
        FItem& Item=Scan.Items[I];
        Item.Id=FString::Printf(TEXT("u%lld"),++Serial);
        Widgets.Add(Item.Id,Item.Widget);
        Row->SetStringField(TEXT("id"),Item.Id);
        Rows.Add(MakeShared<FJsonValueObject>(Row));
        // The shorter list of earlier versions: buttons that can be clicked where they are.
        if (Buttons.Num()<16 && Item.Kind==TEXT("button") && NotReady(Item).IsEmpty())
        {
            auto Short=MakeShared<FJsonObject>();
            Short->SetStringField(TEXT("button"),Item.Id);
            Short->SetNumberField(TEXT("x"),Row->GetNumberField(TEXT("x")));
            Short->SetNumberField(TEXT("y"),Row->GetNumberField(TEXT("y")));
            Buttons.Add(MakeShared<FJsonValueObject>(Short));
        }
    }
    auto R=Status(TEXT("ok"));
    R->SetArrayField(TEXT("widgets"),Rows);
    R->SetArrayField(TEXT("buttons"),Buttons);
    R->SetBoolField(TEXT("truncated"),Scan.Truncated);
    R->SetStringField(TEXT("coverage"),
        TEXT("main viewport Slate only: no 3D world widgets, other windows, open dropdowns or Canvas"));
    if (Private) R->SetStringField(TEXT("labels"),TEXT("buttons_only"));
    return R;
}

FString FLiveUI::Signature(UGameViewportClient* V,bool Own)
{
    const FOwnWindow Window(V,Own);
    FScan Scan;
    if (!Scan.Run(V)) return {};
    FString Out;
    for (const auto& Item:Scan.Items)
    {
        const auto Row=MakeShared<FJsonObject>();
        Holds(Item,Row,false);
        Out+=FString::Printf(TEXT("%p|%s|%s|%d%d%d%d%d"),Item.Widget.Get(),*Item.Kind,*Item.Label,
            Item.Enabled,Item.Offscreen,Item.Painted,Item.Covered,Item.Focused);
        for (const TCHAR* Key:{TEXT("checked"),TEXT("value"),TEXT("empty")})
            if (const auto Value=Row->TryGetField(Key))
            {
                FString Held;
                Value->TryGetString(Held);
                Out+=FString::Printf(TEXT("|%s"),*Held);
            }
        Out+=TEXT("\n");
    }
    return Out;
}

FObject FLiveUI::Click(UGameViewportClient* V,APlayerController* PC,const FString& Target,TOptional<double> At,
    TWeakPtr<SWidget>* Acted,bool Private,const TSharedPtr<SWidget>& Scrolled)
{
    if (const FString Reason=Refuse(V); !Reason.IsEmpty()) return Status(Reason);
    if (At.IsSet() && !(*At>=0 && *At<=1)) return Status(TEXT("invalid_at"));
    FScan Scan;
    FItem Item;
    if (auto R=Resolve(*this,V,Target,{TEXT("button"),TEXT("checkbox"),TEXT("slider"),TEXT("combo")},Private,Scan,Item))
        return R;
    // The same words must still mean the widget that was scrolled to.
    if (Scrolled && Item.Widget!=Scrolled) return Status(TEXT("stale_widget"));
    if (Item.Kind==TEXT("text")) return Status(TEXT("use_ui_type"));
    if (Item.Kind==TEXT("scroll")) return Status(TEXT("not_clickable"));
    if (At.IsSet() && Item.Kind!=TEXT("slider")) return Status(TEXT("invalid_at"));
    if (const FString Reason=NotReady(Item); !Reason.IsEmpty())
    {
        // Only a caller that can wait is told to, and it asks once. Nothing moves for a click that would be refused.
        if (Reason==TEXT("scrolled_out") && PointerBusy(V)) return Status(TEXT("pointer_busy"));
        if (Reason==TEXT("scrolled_out") && Acted && !Scrolled && BringIntoView(Scan,Item))
        {
            *Acted=Item.Widget;
            return Status(TEXT("scrolling"));
        }
        return Refused(Reason,Item);
    }
    FVector2D Point=Item.Point;
    if (At.IsSet())
    {
        // A vertical slider fills from the bottom.
        const auto* Slider=Cast<USlider>(Item.Source);
        if (Slider && Slider->GetOrientation()==Orient_Vertical)
            Point.Y=Item.Rect.Bottom-1-*At*FMath::Max(0.f,Item.Rect.Bottom-Item.Rect.Top-2);
        else Point.X=Item.Rect.Left+1+*At*FMath::Max(0.f,Item.Rect.Right-Item.Rect.Left-2);
    }
    // Slate gives no widget the mouse while Unreal is not the active application, and an agent often plays while the
    // user works in another window. This pointer is the agent's own, so it is taken for as long as the click lasts.
    auto& App=FSlateApplication::Get();
    const bool Inactive=App.GetHandleDeviceInputWhenApplicationNotActive();
    App.SetHandleDeviceInputWhenApplicationNotActive(true);
    ON_SCOPE_EXIT { App.SetHandleDeviceInputWhenApplicationNotActive(Inactive); };
    FPointerLoan Loan{V,PC};
    if (const FString Reason=Loan.Take(); !Reason.IsEmpty()) return Status(Reason);
    FWidgetPath Path;
    if (const FString Reason=Hit(V,Item,Point,Path); !Reason.IsEmpty()) return Status(Reason);
    Widgets.Reset();
    const auto Root=GameLayerWidget(V);
    if (!Root) return Status(TEXT("ui_unavailable"));
    const auto Current=Item.Widget;
    TSet<FKey> Down{EKeys::LeftMouseButton}, Up;
    App.RoutePointerMoveEvent(Path,FPointerEvent(0,Point,App.GetCursorPos(),Up,EKeys::Invalid,0,{}),false);
    Path=Under(Point);
    if (!Path.IsValid() || !Path.ContainsWidget(Root.Get()) || !Path.ContainsWidget(Current.Get()) ||
        !Current->IsHovered() || !Current->IsEnabled() || App.HasAnyMouseCaptor()) return Status(TEXT("hover_changed"));
    const FReply Pressed=App.RoutePointerDownEvent(Path,FPointerEvent(0,Point,Point,Down,EKeys::LeftMouseButton,0,{}));
    const bool Press=Pressed.IsEventHandled();
    // A button answers its release as handled even when it ran nothing. It runs only while it is hovered and has the
    // mouse that it asked for on the press. A slider has moved by now, so it is left out.
    const auto Captor=Item.Kind==TEXT("slider") ? nullptr : Pressed.GetMouseCaptor();
    if (Captor && !Captor->IsHovered())
        App.RoutePointerMoveEvent(Under(Point),FPointerEvent(0,Point,Point,Down,EKeys::Invalid,0,{}),false);
    const bool Hovered=!Captor || Captor->IsHovered();
    const bool Captured=!Captor || Captor->HasMouseCapture();
    const bool Release=App.RoutePointerUpEvent(Path,FPointerEvent(0,Point,Point,Up,EKeys::LeftMouseButton,0,{})).IsEventHandled();
    if (Acted) *Acted=Current;
    auto R=Status(!Hovered || !Captured ? TEXT("hover_changed") :
        Press && Release ? TEXT("delivered") : TEXT("pointer_unhandled"));
    if (!Hovered || !Captured)
    {
        if (App.HasAnyMouseCaptor()) App.ReleaseAllPointerCapture();
        R->SetBoolField(TEXT("hovered"),Hovered);
        R->SetBoolField(TEXT("captured"),Captured);
    }
    R->SetBoolField(TEXT("down_handled"),Press);
    R->SetBoolField(TEXT("up_handled"),Release);
    R->SetStringField(TEXT("button"),Target);
    return R;
}

FObject FLiveUI::Act(UGameViewportClient* V,APlayerController* PC,const FObject& Q,TWeakPtr<SWidget>& Acted,
    const TSharedPtr<SWidget>& Scrolled)
{
    const FOwnWindow Window(V,OwnWindow);
    const FString Action=Field(Q,TEXT("action"));
    // A field that the game focused on opening its menu: the menu still works, its texts stay private.
    const bool Private=PrivateField(V ? V->GetWorld() : nullptr);
    if (Action==TEXT("click"))
    {
        TOptional<double> At;
        double Value=0;
        if (Q->HasField(TEXT("at")))
        {
            if (!Q->TryGetNumberField(TEXT("at"),Value)) return Status(TEXT("invalid_at"));
            At=Value;
        }
        return Click(V,PC,Field(Q,TEXT("widget")),At,&Acted,Private,Scrolled);
    }
    if (Action==TEXT("type")) return Type(*this,V,Q,Acted,Private);
    if (Action==TEXT("scroll")) return Scroll(*this,V,PC,Q,Acted,Private);
    if (Action==TEXT("key")) return MenuKey(V,Field(Q,TEXT("key")));
    return Status(TEXT("unsupported_action"));
}

FObject FLiveUI::Row(UGameViewportClient* V,const TWeakPtr<SWidget>& Widget,bool Private,bool Own)
{
    const FOwnWindow Window(V,Own);
    const auto Pinned=Widget.Pin();
    FScan Scan;
    if (!Pinned || !Scan.Run(V)) return {};
    const FItem* Item=Scan.Find(Pinned);
    return Item ? Json(Scan,*Item,Private) : FObject();
}
}
