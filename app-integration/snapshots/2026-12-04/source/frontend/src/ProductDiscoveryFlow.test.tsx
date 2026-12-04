import {cleanup,fireEvent,render,screen,waitFor} from '@testing-library/react';
import {afterEach,expect,it,vi} from 'vitest';
import MirayExplore from './MirayExplore';
import {createMirayExploreSearch} from './mirayExploreSearch';
afterEach(cleanup);
it('an identified discovery product reaches the existing portfolio action without a candidate-save approval step',async()=>{
 const add=vi.fn();const discovered={id:'found-synthetic',brand:'합성 브랜드',name:'합성 수분크림',option:'50ml',evidenceStatus:'review_required' as const};
 const discover=vi.fn(async()=>[discovered]);
 render(<MirayExplore search={createMirayExploreSearch({searchProducts:async()=>[],discoverProducts:discover})} onRegisterProduct={add}/>);
 fireEvent.change(screen.getByLabelText('제품명 또는 브랜드'),{target:{value:'합성 수분크림'}});fireEvent.click(screen.getByRole('button',{name:'검색'}));
 fireEvent.click(await screen.findByRole('button',{name:/합성 수분크림/}));
 expect(screen.queryByText('정보 출처')).not.toBeInTheDocument();expect(screen.queryByRole('link',{name:'제품 출처 보기'})).not.toBeInTheDocument();
 expect(screen.getByText('전성분 정보를 아직 확인하지 못했어요.')).toBeInTheDocument();
 expect(add).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole('button',{name:'내 화장품에 추가'}));
 await waitFor(()=>expect(add).toHaveBeenCalledOnce());expect(add.mock.calls[0][0]).toMatchObject({...discovered,matchSource:'catalog'});
});
