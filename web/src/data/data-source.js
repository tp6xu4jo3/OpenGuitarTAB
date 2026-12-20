import { ServerDataSource } from './server-data-source.js';
export function createDataSource(runtime = {}) {
  const { target = 'server', ...options } = runtime;
  if (target !== 'server') throw new Error('INVALID_DATA_SOURCE_TARGET:' + target);
  return new ServerDataSource(options);
}
export const dataSource = createDataSource();
