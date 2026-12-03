import {render,screen,fireEvent,cleanup,within,waitFor} from '@testing-library/react';
import {afterEach,expect,it,vi} from 'vitest';
import MirayExplore from './MirayExplore';
import {readRecentSearches,writeRecentSearches} from './recentProductSearches';
afterEach(()=>{cleanup();localStorage.clear();vi.restoreAllMocks();});
it('persists searches, reuses them, deduplicates and deletes individually or together',async()=>{
 const search=vi.fn(async(_query:string)=>[]);
 let view=render(<MirayExplore search={search}/>);
 const run=async(term:string)=>{fireEvent.change(screen.getByRole('textbox'),{target:{value:term}});fireEvent.click(screen.getByRole('button',{name:'검색'}));await screen.findByText('제품을 찾지 못했어요. 브랜드와 제품명을 다시 확인해 주세요.');};
 await run('로션');await run('크림');
 view.unmount();view=render(<MirayExplore search={search}/>);
 const region=screen.getByRole('region',{name:'최근 검색어'});
 fireEvent.click(within(region).getByRole('button',{name:'로션'}));
 await waitFor(()=>expect(search.mock.calls.at(-1)?.[0]).toBe('로션'));
 expect(readRecentSearches()).toEqual(['로션','크림']);
 fireEvent.click(screen.getByRole('button',{name:'로션 검색어 삭제'}));expect(readRecentSearches()).toEqual(['크림']);
 fireEvent.click(screen.getByRole('button',{name:'전체 삭제'}));expect(screen.queryByRole('region',{name:'최근 검색어'})).toBeNull();
});
it('bounds and validates stored history, and tolerates unavailable storage',()=>{
 writeRecentSearches(Array.from({length:12},(_,i)=>String(i)));expect(readRecentSearches()).toHaveLength(10);
 localStorage.setItem('poppy.recent-product-searches.v1','[null,12,"크림","크림"]');expect(readRecentSearches()).toEqual(['크림']);
 vi.spyOn(Storage.prototype,'setItem').mockImplementation(()=>{throw Error('blocked');});expect(writeRecentSearches(['토너'])).toEqual(['토너']);
});
