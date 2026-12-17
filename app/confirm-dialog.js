'use strict';
// In-app confirmation for actions that replace or drop work, in the same style as other dialogs.
// 取消 is the default: it has focus, and Esc, a click outside and the browser's back button all answer no.
function askConfirm({title='请确认',message='',confirmLabel='继续',cancelLabel='取消'}={}){
 return new Promise(resolve=>{
  const box=document.createElement('dialog');
  box.className='confirm-dialog';
  box.setAttribute('role','alertdialog');
  box.setAttribute('aria-labelledby','confirm-dialog-title');
  box.setAttribute('aria-describedby','confirm-dialog-message');
  box.innerHTML='<h2 id="confirm-dialog-title"></h2><p id="confirm-dialog-message"></p><div class="dialog-actions"><button type="button" class="button subtle" data-confirm="no"></button><button type="button" class="button primary" data-confirm="yes"></button></div>';
  box.querySelector('h2').textContent=title;
  box.querySelector('p').textContent=message;
  box.querySelector('[data-confirm="no"]').textContent=cancelLabel;
  box.querySelector('[data-confirm="yes"]').textContent=confirmLabel;
  let answer=false,pressedOutside=false;
  const outside=event=>{
   if(event.target!==box||!box.getBoundingClientRect)return false;
   const r=box.getBoundingClientRect();
   return event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom;
  };
  box.addEventListener('pointerdown',event=>{pressedOutside=outside(event);});
  box.addEventListener('click',event=>{
   const choice=event.target.closest?.('[data-confirm]');
   if(choice){answer=choice.dataset.confirm==='yes';box.close();}
   else if(pressedOutside&&outside(event))box.close();
  });
  box.addEventListener('close',()=>{box.remove();resolve(answer);},{once:true});
  document.body.append(box);
  // A page that cannot show a modal answers no rather than leaving the caller waiting.
  try{box.showModal();box.querySelector('[data-confirm="no"]').focus();}
  catch{box.remove();resolve(false);}
 });
}
