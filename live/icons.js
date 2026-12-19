const paths={
 alert:'M10.3 4a2 2 0 0 1 3.4 0l8.1 14a2 2 0 0 1-1.7 3H3.9a2 2 0 0 1-1.7-3z M12 9v5 M12 17v.2',
 dashboard:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
 library:'M4 4v16 M9 4v16 M14 5l5 15 M3 7h2 M8 17h2 M15 9l3-1',
 queue:'M3 5h18 M3 11h12 M3 17h8 M16 14l6 4-6 4z',
 profiles:'M3 6h4m4 0h10M3 12h10m4 0h4M3 18h4m4 0h10 M7 4h4v4H7z M13 10h4v4h-4z M7 16h4v4H7z',
 history:'M3 11a9 9 0 1 1 2 7 M3 5v6h6 M12 7v5l3 2',
 settings:'M10 2h4l.7 2.6 2.1 1.2 2.6-.6 2 3.5-1.9 2V13l1.9 2.2-2 3.5-2.6-.6-2.1 1.2L14 22h-4l-.7-2.7-2.1-1.2-2.6.6-2-3.5L4.5 13v-2.3l-1.9-2 2-3.5 2.6.6 2.1-1.2z M15.5 12a3.5 3.5 0 1 0-7 0 3.5 3.5 0 1 0 7 0',
 cluster:'M9 3h6v5H9z M2 16h7v5H2z M15 16h7v5h-7z M12 8v4 M5.5 16v-4h13v4',
 pc:'M3 3h18q1 0 1 2v11q0 1-1 1H3q-1 0-1-1V5q0-2 1-2M8 21h8m-4-4v4',
 folder:'M2 6a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2z',
 scan:'M8 3H4q-1 0-1 1v4 M16 3h4q1 0 1 1v4 M21 16v4q0 1-1 1h-4 M3 16v4q0 1 1 1h4 M3 12h18',
 flask:'M9 3h6 M10 3v7L4 19q-1 2 2 2h12q3 0 2-2l-6-9V3 M8 14h8',
 disk:'M2 13l3-9h14l3 9 M4 13h16q2 0 2 2v4q0 1-2 1H4q-2 0-2-1v-4q0-2 2-2 M6 16.5h.1 M10 16.5h.1',
 film:'M3 4h18v16H3z M7 4v16 M17 4v16 M3 9h4 M3 15h4 M17 9h4 M17 15h4',
 compress:'M4 4l6 6 M4 10h6V4 M20 20l-6-6 M14 20v-6h6 M4 20l4-4 M20 4l-4 4',
 pulse:'M2 12h4l3-9 5 18 3-9h5',
 wave:'M3 10v4 M7.5 6v12 M12 3v18 M16.5 7v10 M21 10v4',
 arrow:'M4 12h16m-6-6 6 6-6 6', chevron:'M9 6l6 6-6 6',
 pause:'M7 5h3v14H7z M15 5h3v14h-3z', play:'M6 4l13 8-13 8z', stop:'M5 5h14v14H5z',
 logs:'M5 3h14v18H5z M8 8h8 M8 12h8 M8 16h5',
 log:'M4 4h16v16H4z M8 9l3 3-3 3 M13 15h3',
 clock:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0 M12 6v6l4 2',
 speed:'M3 18a10 10 0 1 1 18 0z M12 14l5-6',
 more:'M5 12h.01 M12 12h.01 M19 12h.01', grip:'M9 5h.01 M9 12h.01 M9 19h.01 M15 5h.01 M15 12h.01 M15 19h.01',
 menu:'M3 6h18 M3 12h18 M3 18h18', close:'M6 6l12 12M6 18 18 6',
 search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6',
 plus:'M5 12h14M12 5v14', check:'M4 12l5 5L20 6', top:'M12 21V8m-6 6 6-6 6 6 M5 3h14', down:'M12 4v16m-6-6 6 6 6-6',
 edit:'M4 16 17 3l4 4L8 20l-5 1z M14 6l4 4', trash:'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7m4-7v7',
 panel:'M3 4h18v16H3z M9 4v16', restore:'M4 5v6h6 M4 11a8 8 0 1 1 1 6',
}
Object.assign(paths,{'quality lab':paths.flask,'library health':paths.pulse,
 analytics:'M3 3v18h18 M7 16l4-5 4 2 6-8 M16 5h5v5',automation:paths.clock})
function icon(name,size=18){
 const width=['grip','more'].includes(name)?3.7:1.8
 return `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="${['pause','stop','play'].includes(name)?'currentColor':'none'}" stroke="currentColor" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]}"/></svg>`
}
