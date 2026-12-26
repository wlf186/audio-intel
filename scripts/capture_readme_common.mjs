export function demoWav(seconds=12,rate=16000){
 const sampleCount=seconds*rate
 const buffer=Buffer.alloc(44+sampleCount*2)
 buffer.write('RIFF',0);buffer.writeUInt32LE(36+sampleCount*2,4);buffer.write('WAVE',8)
 buffer.write('fmt ',12);buffer.writeUInt32LE(16,16);buffer.writeUInt16LE(1,20);buffer.writeUInt16LE(1,22)
 buffer.writeUInt32LE(rate,24);buffer.writeUInt32LE(rate*2,28);buffer.writeUInt16LE(2,32);buffer.writeUInt16LE(16,34)
 buffer.write('data',36);buffer.writeUInt32LE(sampleCount*2,40)
 for(let index=0;index<sampleCount;index++){
  const envelope=Math.min(1,index/(rate*.2),(sampleCount-index)/(rate*.2))
  const time=index/rate
  const level=Math.abs(Math.sin(1.2*time)*Math.sin(7*time)*Math.cos(17*time))
  const sample=Math.sin(2*Math.PI*180*time)*.58*level*envelope
  buffer.writeInt16LE(Math.round(sample*32767),44+index*2)
 }
 return buffer
}

export async function webpFromPng(browser,png,quality=.9){
 const codec=await browser.newPage({viewport:{width:16,height:16}})
 const encoded=await codec.evaluate(async ({data,qualityValue})=>{
  const image=new Image()
  image.src=`data:image/png;base64,${data}`
  await image.decode()
  const canvas=document.createElement('canvas')
  canvas.width=image.naturalWidth;canvas.height=image.naturalHeight
  canvas.getContext('2d').drawImage(image,0,0)
  return canvas.toDataURL('image/webp',qualityValue).split(',')[1]
 },{data:png.toString('base64'),qualityValue:quality})
 await codec.close()
 return Buffer.from(encoded,'base64')
}
