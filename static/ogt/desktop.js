import { startApplication } from './src/bootstrap.js';
import { LocalLibraryDataSource } from './local-library-data-source.js';

function createProjectLinks(work, createElement) {
  const projects = work.projects || [];
  if (!projects.length) return [];
  const links = createElement('div', 'work-card-projects');
  for (const project of projects) {
    const link = createElement('a', 'work-card-project', projects.length > 1 ? project.name : '開啟專案');
    link.href = `/studio?project=${encodeURIComponent(project.id)}`;
    link.title = `在 AI 編譜開啟 ${project.file}`;
    links.appendChild(link);
  }
  return [links];
}

{
  await startApplication(new LocalLibraryDataSource(), {
    extraScripts: [new URL('./local-app.js', import.meta.url).href],
    renderWorkExtras: createProjectLinks
  });
}
