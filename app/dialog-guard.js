'use strict';
// Text typed into a dialog form survives an accidental dismissal. A click outside, Esc, 关闭 / 取消
// and the browser's back button ask first; a submit, and the close that follows it, do not.
// Only forms that submit something count; search boxes, checkboxes and choices are quick to redo.
const dialogEdits=new WeakMap();
const dialogTypedField='textarea[name],input[name]:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=search]):not([type=file]):not([type=range]):not([type=color]),[contenteditable="true"]';
const dialogCloseControl='[data-action="close-dialog"],[data-action="production-close"]';
const dialogStartField='input:not([type=hidden]):not([disabled]):not([readonly]),select:not([disabled]),textarea:not([disabled]):not([readonly]),[contenteditable="true"]';
let dialogEscapeHandled=false;

function dialogForm(dialog){return dialog?.querySelector('form')||null;}
function dialogNeedsConfirm(dialog){
 const form=dialogForm(dialog);
 return !!form&&dialogEdits.has(form)&&form.dataset.submitting!=='true'&&!!dialog.querySelector(dialogCloseControl);
}
function dialogEndAsking(dialog){
 dialog.querySelector('.dialog-discard')?.remove();
 dialog.querySelector('.asking-discard')?.classList.remove('asking-discard');
}
function dialogAskDiscard(dialog){
 let bar=dialog.querySelector('.dialog-discard');
 if(!bar){
  const form=dialogForm(dialog),row=form.querySelector(':scope>.dialog-actions,:scope>footer');
  bar=document.createElement('div');bar.className='dialog-discard';bar.setAttribute('role','alert');
  bar.innerHTML='<span>填写的内容还没有提交，关闭后会丢失。</span><button type="button" class="button subtle small" data-discard="keep">继续编辑</button><button type="button" class="button small dialog-discard-close" data-discard="close">放弃并关闭</button>';
  if(row){row.classList.add('asking-discard');row.append(bar);}else form.append(bar);
 }
 bar.querySelector('[data-discard="keep"]').focus();
}
function dialogKeepEditing(dialog){
 dialogEndAsking(dialog);
 const field=dialogEdits.get(dialogForm(dialog));
 if(field?.isConnected)field.focus();
}
// The close a click on 关闭 makes. Dialogs that refuse to close (sign-in, a deletion in progress) stay open.
function requestDialogClose(dialog){
 if(!dialog?.open)return;
 if(dialogNeedsConfirm(dialog)){dialogAskDiscard(dialog);return;}
 const close=[...dialog.querySelectorAll(dialogCloseControl)].find(button=>!button.disabled);
 if(close){close.click();return;}
 if(dialog.dispatchEvent(new Event('cancel',{cancelable:true})))dialog.close();
}
// A dialog with fields starts in its first field that can take focus (fields in a folded section cannot);
// one without starts on itself, so Enter does not press 关闭.
function focusDialogStart(dialog){
 if(!dialog?.open||dialog.querySelector('[autofocus]'))return;
 for(const field of dialog.querySelectorAll(dialogStartField)){
  if(!field.getClientRects().length)continue;
  field.focus();if(document.activeElement===field)return;
 }
 dialog.tabIndex=-1;dialog.focus({preventScroll:true});
}

// Content the user brought in another way (a chosen file read into a field) counts as typed.
function markDialogEdited(field){
 const form=field?.closest?.('form'),dialog=form?.closest('dialog[open]');
 if(!dialog||!form.querySelector('[type=submit]'))return;
 dialogEdits.set(form,field);
}
document.addEventListener('input',event=>{
 if(event.isTrusted&&event.target.matches?.(dialogTypedField))markDialogEdited(event.target);
},true);
document.addEventListener('click',event=>{
 const choice=event.target.closest?.('[data-discard]');
 if(choice){
  const dialog=choice.closest('dialog');event.preventDefault();
  if(choice.dataset.discard==='close'){dialogEdits.delete(dialogForm(dialog));dialogEndAsking(dialog);requestDialogClose(dialog);}
  else dialogKeepEditing(dialog);
  return;
 }
 const dialog=event.target.closest?.(dialogCloseControl)?.closest('dialog[open]');
 if(!dialog||!dialogNeedsConfirm(dialog))return;
 event.preventDefault();event.stopImmediatePropagation();dialogAskDiscard(dialog);
},true);
// Handle Esc before the dialog's own cancel: a prevented cancel can stop being cancelable on a second Esc.
document.addEventListener('keydown',event=>{
 if(event.key!=='Escape'||event.isComposing||event.defaultPrevented||document.querySelector('.select-menu, .prompt-suggestions, .prompt-replace'))return;
 const dialog=[...document.querySelectorAll('dialog[open]')].at(-1);
 const asking=!!dialog?.querySelector('.dialog-discard');
 if(!asking&&!dialogNeedsConfirm(dialog))return;
 event.preventDefault();dialogEscapeHandled=true;setTimeout(()=>{dialogEscapeHandled=false;});
 if(asking)dialogKeepEditing(dialog);else dialogAskDiscard(dialog);
});
document.addEventListener('cancel',event=>{
 const dialog=event.target;
 if(dialog?.tagName!=='DIALOG'||!dialogEscapeHandled&&!dialogNeedsConfirm(dialog))return;
 event.preventDefault();event.stopImmediatePropagation();
 if(!dialogEscapeHandled)dialogAskDiscard(dialog);
},true);
// Once closed, what was typed is submitted or discarded; a form shown again (a stacked service form) keeps its own mark.
document.addEventListener('close',event=>{
 const dialog=event.target;if(dialog?.tagName!=='DIALOG')return;
 dialogEndAsking(dialog);dialogEdits.delete(dialogForm(dialog));
},true);
