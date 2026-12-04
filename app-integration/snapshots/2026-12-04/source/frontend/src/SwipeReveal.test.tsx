import {fireEvent,render,screen} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import SwipeReveal from './SwipeReveal';
function pointer(target:HTMLElement,type:string,x:number,y=100){
 const event=new MouseEvent(type,{bubbles:true,clientX:x,clientY:y,button:0});
 Object.defineProperties(event,{pointerId:{value:1},isPrimary:{value:true}});fireEvent(target,event);
}
function setup(){
 const remove=vi.fn(),schedule=vi.fn();
 const view=render(<SwipeReveal label="크림" resetKey="a" action={<button onClick={remove}>삭제</button>}><button onClick={schedule}>일정</button><button className="miray-order-handle">손잡이</button></SwipeReveal>);
 const content=view.container.querySelector('.pp-swipe-content') as HTMLElement;
 Object.assign(content,{setPointerCapture:vi.fn(),hasPointerCapture:()=>true,releasePointerCapture:vi.fn()});
 return {...view,content,remove,schedule};
}
it('reveals on a left swipe without deleting or opening the child, then accepts the explicit action',()=>{
 const {content,remove,schedule}=setup();expect(screen.queryByRole('button',{name:'삭제'})).toBeNull();
 pointer(content,'pointerdown',220);pointer(content,'pointermove',110);pointer(content,'pointerup',110);
 fireEvent.click(screen.getByRole('button',{name:'일정'}),{detail:1});expect(schedule).not.toHaveBeenCalled();expect(remove).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole('button',{name:'삭제'}));expect(remove).toHaveBeenCalledOnce();
});
it.each(['vertical','cancel','handle','short'])('does not reveal for %s movement',kind=>{
 const {content,remove}=setup();const target=kind==='handle'?screen.getByRole('button',{name:'손잡이'}):content;
 pointer(target,'pointerdown',220);
 if(kind==='vertical'){pointer(target,'pointermove',216,160);pointer(target,'pointermove',110,160);}
 else pointer(target,'pointermove',kind==='short'?200:110);
 pointer(target,kind==='cancel'?'pointercancel':'pointerup',kind==='short'?200:110,kind==='vertical'?160:100);
 expect(screen.queryByRole('button',{name:'삭제'})).toBeNull();expect(remove).not.toHaveBeenCalled();
});
it('closes on a right swipe and resets the revealed action for a new account frame',()=>{
 const {content,rerender,remove}=setup();
 pointer(content,'pointerdown',220);pointer(content,'pointermove',110);pointer(content,'pointerup',110);
 pointer(content,'pointerdown',110);pointer(content,'pointermove',220);pointer(content,'pointerup',220);
 expect(screen.queryByRole('button',{name:'삭제'})).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'크림 작업 메뉴'}));
 expect(screen.getByRole('button',{name:'삭제'})).toBeVisible();
 rerender(<SwipeReveal label="크림" resetKey="b" action={<button onClick={remove}>삭제</button>}>제품</SwipeReveal>);
 expect(screen.queryByRole('button',{name:'삭제'})).toBeNull();expect(remove).not.toHaveBeenCalled();
});
it('supports keyboard disclosure and Escape without changing data',async()=>{
 const {remove}=setup(),user=userEvent.setup(),toggle=screen.getByRole('button',{name:'크림 작업 메뉴'});
 toggle.focus();await user.keyboard('{Enter}');expect(screen.getByRole('button',{name:'삭제'})).toBeVisible();
 await user.keyboard('{Escape}');expect(toggle).toHaveFocus();expect(toggle).toHaveAttribute('aria-expanded','false');expect(remove).not.toHaveBeenCalled();
});
