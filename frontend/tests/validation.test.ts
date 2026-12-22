import {describe,it,expect} from 'vitest';
import {estimate,consoleURL,csvCell,parseVMConfig} from '../src/services/validation';
import {pricing,catalog} from '../src/mocks/fixtures';
describe('frontend utilities',()=>{it('contains all thirteen catalog choices',()=>expect(catalog).toHaveLength(13));it('calculates 20 CT/h for the task example',()=>expect(estimate(pricing,'vm',4,8192,80,1000).hourly).toBe(20));it('does not allow arbitrary console destinations',()=>expect(()=>consoleURL('//evil.test','https://cloud.test')).toThrow());it('sanitizes CSV formulas',()=>expect(csvCell('=SUM(A1)')).toBe('"\'=SUM(A1)"'));it('rejects uploaded guest secrets',()=>expect(()=>parseVMConfig('{"password":"demo"}')).toThrow());});
