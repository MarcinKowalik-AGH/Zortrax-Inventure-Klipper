; r0323 range 0x08014B9C .. 0x08014BB0
 8014b9c: b508         	push	{r3, lr}
 8014b9e: f7ff ffbb    	bl	0x8014b18 <image_start+0x4b18> @ imm = #-0x8a
 8014ba2: f7ff ffe7    	bl	0x8014b74 <image_start+0x4b74> @ imm = #-0x32
 8014ba6: b108         	cbz	r0, 0x8014bac <image_start+0x4bac> @ imm = #0x2
 8014ba8: 6940         	ldr	r0, [r0, #0x14]
 8014baa: bd08         	pop	{r3, pc}
 8014bac: 20e6         	movs	r0, #0xe6
 8014bae: e7fc         	b	0x8014baa <image_start+0x4baa> @ imm = #-0x8
; r0323 range 0x080163C4 .. 0x08016418
 80163c4: 4a15         	ldr	r2, [pc, #0x54]         @ 0x801641c <image_start+0x641c>
 80163c6: b510         	push	{r4, lr}
 80163c8: ca07         	ldm	r2, {r0, r1, r2}
 80163ca: 2300         	movs	r3, #0x0
 80163cc: f001 fa78    	bl	0x80178c0 <image_start+0x78c0> @ imm = #0x14f0
 80163d0: f00a fbc8    	bl	0x8020b64 <image_start+0x10b64> @ imm = #0xa790
 80163d4: 2000         	movs	r0, #0x0
 80163d6: f7fe fbe1    	bl	0x8014b9c <image_start+0x4b9c> @ imm = #-0x183e
 80163da: 4604         	mov	r4, r0
 80163dc: 2001         	movs	r0, #0x1
 80163de: f7fe fbdd    	bl	0x8014b9c <image_start+0x4b9c> @ imm = #-0x1846
 80163e2: 2201         	movs	r2, #0x1
 80163e4: 4601         	mov	r1, r0
 80163e6: 4620         	mov	r0, r4
 80163e8: f00a ff90    	bl	0x802130c <image_start+0x1130c> @ imm = #0xaf20
 80163ec: b120         	cbz	r0, 0x80163f8 <image_start+0x63f8> @ imm = #0x8
 80163ee: 4a0c         	ldr	r2, [pc, #0x30]         @ 0x8016420 <image_start+0x6420>
 80163f0: 2301         	movs	r3, #0x1
 80163f2: ca07         	ldm	r2, {r0, r1, r2}
 80163f4: f001 fa64    	bl	0x80178c0 <image_start+0x78c0> @ imm = #0x14c8
 80163f8: 4b0a         	ldr	r3, [pc, #0x28]         @ 0x8016424 <image_start+0x6424>
 80163fa: 2100         	movs	r1, #0x0
 80163fc: 8818         	ldrh	r0, [r3]
 80163fe: f00a fe41    	bl	0x8021084 <image_start+0x11084> @ imm = #0xac82
 8016402: 4b09         	ldr	r3, [pc, #0x24]         @ 0x8016428 <image_start+0x6428>
 8016404: 2101         	movs	r1, #0x1
 8016406: 8818         	ldrh	r0, [r3]
 8016408: f00a fe3c    	bl	0x8021084 <image_start+0x11084> @ imm = #0xac78
 801640c: e8bd 4010    	pop.w	{r4, lr}
 8016410: 4b06         	ldr	r3, [pc, #0x18]         @ 0x801642c <image_start+0x642c>
 8016412: 4a07         	ldr	r2, [pc, #0x1c]         @ 0x8016430 <image_start+0x6430>
 8016414: 601a         	str	r2, [r3]
 8016416: f7ff b895    	b.w	0x8015544 <image_start+0x5544> @ imm = #-0xed6
; r0323 range 0x0802130C .. 0x08021468
 802130c: e92d 4ff7    	push.w	{r0, r1, r2, r4, r5, r6, r7, r8, r9, r10, r11, lr}
 8021310: 4c42         	ldr	r4, [pc, #0x108]        @ 0x802141c <image_start+0x1141c>
 8021312: 4d43         	ldr	r5, [pc, #0x10c]        @ 0x8021420 <image_start+0x11420>
 8021314: f8d4 a010    	ldr.w	r10, [r4, #0x10]
 8021318: f8d4 9054    	ldr.w	r9, [r4, #0x54]
 802131c: 782e         	ldrb	r6, [r5]
 802131e: 4680         	mov	r8, r0
 8021320: 2004         	movs	r0, #0x4
 8021322: 460f         	mov	r7, r1
 8021324: 9201         	str	r2, [sp, #0x4]
 8021326: b2f6         	uxtb	r6, r6
 8021328: f7f0 f9a4    	bl	0x8011674 <image_start+0x1674> @ imm = #-0xfcb8
 802132c: b108         	cbz	r0, 0x8021332 <image_start+0x11332> @ imm = #0x2
 802132e: 2001         	movs	r0, #0x1
 8021330: e035         	b	0x802139e <image_start+0x1139e> @ imm = #0x6a
 8021332: f7fe ff0d    	bl	0x8020150 <image_start+0x10150> @ imm = #-0x11e6
 8021336: 9b01         	ldr	r3, [sp, #0x4]
 8021338: b10b         	cbz	r3, 0x802133e <image_start+0x1133e> @ imm = #0x2
 802133a: f7f4 fe7d    	bl	0x8016038 <image_start+0x6038> @ imm = #-0xb306
 802133e: 2100         	movs	r1, #0x0
 8021340: fa1f f088    	uxth.w	r0, r8
 8021344: f7ff fe9e    	bl	0x8021084 <image_start+0x11084> @ imm = #-0x2c4
 8021348: b2b8         	uxth	r0, r7
 802134a: 4f36         	ldr	r7, [pc, #0xd8]         @ 0x8021424 <image_start+0x11424>
 802134c: 4936         	ldr	r1, [pc, #0xd8]         @ 0x8021428 <image_start+0x11428>
 802134e: f7ff fe73    	bl	0x8021038 <image_start+0x11038> @ imm = #-0x31a
 8021352: 683b         	ldr	r3, [r7]
 8021354: 7da2         	ldrb	r2, [r4, #0x16]
 8021356: b11a         	cbz	r2, 0x8021360 <image_start+0x11360> @ imm = #0x6
 8021358: f894 205a    	ldrb.w	r2, [r4, #0x5a]
 802135c: 2a00         	cmp	r2, #0x0
 802135e: d1e6         	bne	0x802132e <image_start+0x1132e> @ imm = #-0x34
 8021360: f503 7b7a    	add.w	r11, r3, #0x3e8
 8021364: f7f9 fc56    	bl	0x801ac14 <image_start+0xac14> @ imm = #-0x6754
 8021368: 4b30         	ldr	r3, [pc, #0xc0]         @ 0x802142c <image_start+0x1142c>
 802136a: 2201         	movs	r2, #0x1
 802136c: 4698         	mov	r8, r3
 802136e: 701a         	strb	r2, [r3]
 8021370: f7f8 fe8b    	bl	0x801a08a <image_start+0xa08a> @ imm = #-0x72ea
 8021374: 9b01         	ldr	r3, [sp, #0x4]
 8021376: b1ab         	cbz	r3, 0x80213a4 <image_start+0x113a4> @ imm = #0x2a
 8021378: f7f4 fe76    	bl	0x8016068 <image_start+0x6068> @ imm = #-0xb314
 802137c: 4b2c         	ldr	r3, [pc, #0xb0]         @ 0x8021430 <image_start+0x11430>
 802137e: 781b         	ldrb	r3, [r3]
 8021380: b183         	cbz	r3, 0x80213a4 <image_start+0x113a4> @ imm = #0x20
 8021382: 2100         	movs	r1, #0x0
 8021384: fa1f f08a    	uxth.w	r0, r10
 8021388: f7ff fe7c    	bl	0x8021084 <image_start+0x11084> @ imm = #-0x308
 802138c: 4926         	ldr	r1, [pc, #0x98]         @ 0x8021428 <image_start+0x11428>
 802138e: fa1f f089    	uxth.w	r0, r9
 8021392: f7ff fe51    	bl	0x8021038 <image_start+0x11038> @ imm = #-0x35e
 8021396: 702e         	strb	r6, [r5]
 8021398: f7f9 fc50    	bl	0x801ac3c <image_start+0xac3c> @ imm = #-0x6760
 802139c: 2000         	movs	r0, #0x0
 802139e: b003         	add	sp, #0xc
 80213a0: e8bd 8ff0    	pop.w	{r4, r5, r6, r7, r8, r9, r10, r11, pc}
 80213a4: f898 3000    	ldrb.w	r3, [r8]
 80213a8: b133         	cbz	r3, 0x80213b8 <image_start+0x113b8> @ imm = #0xc
 80213aa: 2001         	movs	r0, #0x1
 80213ac: f7fe fee8    	bl	0x8020180 <image_start+0x10180> @ imm = #-0x1230
 80213b0: f04f 0300    	mov.w	r3, #0x0
 80213b4: f888 3000    	strb.w	r3, [r8]
 80213b8: 683b         	ldr	r3, [r7]
 80213ba: 455b         	cmp	r3, r11
 80213bc: d9d8         	bls	0x8021370 <image_start+0x11370> @ imm = #-0x50
 80213be: 7da3         	ldrb	r3, [r4, #0x16]
 80213c0: b113         	cbz	r3, 0x80213c8 <image_start+0x113c8> @ imm = #0x4
 80213c2: f894 305a    	ldrb.w	r3, [r4, #0x5a]
 80213c6: bb23         	cbnz	r3, 0x8021412 <image_start+0x11412> @ imm = #0x48
 80213c8: 2000         	movs	r0, #0x0
 80213ca: f7fe fed9    	bl	0x8020180 <image_start+0x10180> @ imm = #-0x124e
 80213ce: 683b         	ldr	r3, [r7]
 80213d0: 2003         	movs	r0, #0x3
 80213d2: f503 7b7a    	add.w	r11, r3, #0x3e8
 80213d6: f7ff fbd5    	bl	0x8020b84 <image_start+0x10b84> @ imm = #-0x856
 80213da: b920         	cbnz	r0, 0x80213e6 <image_start+0x113e6> @ imm = #0x8
 80213dc: 2003         	movs	r0, #0x3
 80213de: f7fd fa5b    	bl	0x801e898 <image_start+0xe898> @ imm = #-0x2b4a
 80213e2: 2800         	cmp	r0, #0x0
 80213e4: d0c4         	beq	0x8021370 <image_start+0x11370> @ imm = #-0x78
 80213e6: 2100         	movs	r1, #0x0
 80213e8: fa1f f08a    	uxth.w	r0, r10
 80213ec: f7ff fe4a    	bl	0x8021084 <image_start+0x11084> @ imm = #-0x36c
 80213f0: 490d         	ldr	r1, [pc, #0x34]         @ 0x8021428 <image_start+0x11428>
 80213f2: fa1f f089    	uxth.w	r0, r9
 80213f6: f7ff fe1f    	bl	0x8021038 <image_start+0x11038> @ imm = #-0x3c2
 80213fa: f7f9 fc1f    	bl	0x801ac3c <image_start+0xac3c> @ imm = #-0x67c2
 80213fe: 2100         	movs	r1, #0x0
 8021400: 2003         	movs	r0, #0x3
 8021402: f7ff fbfd    	bl	0x8020c00 <image_start+0x10c00> @ imm = #-0x806
 8021406: 2100         	movs	r1, #0x0
 8021408: 2003         	movs	r0, #0x3
 802140a: f7fd fa55    	bl	0x801e8b8 <image_start+0xe8b8> @ imm = #-0x2b56
 802140e: 702e         	strb	r6, [r5]
 8021410: e7c4         	b	0x802139c <image_start+0x1139c> @ imm = #-0x78
 8021412: 702e         	strb	r6, [r5]
 8021414: f7f9 fc12    	bl	0x801ac3c <image_start+0xac3c> @ imm = #-0x67dc
 8021418: e789         	b	0x802132e <image_start+0x1132e> @ imm = #-0xee
 802141a: bf00         	nop
 802141c: 9490         	str	r4, [sp, #0x240]
 802141e: 2000         	movs	r0, #0x0
 8021420: 0013         	movs	r3, r2
 8021422: 2000         	movs	r0, #0x0
 8021424: 0b20         	lsrs	r0, r4, #0xc
 8021426: 2000         	movs	r0, #0x0
 8021428: 94d4         	str	r4, [sp, #0x350]
 802142a: 2000         	movs	r0, #0x0
 802142c: 4b31         	ldr	r3, [pc, #0xc4]         @ 0x80214f4 <image_start+0x114f4>
 802142e: 2000         	movs	r0, #0x0
 8021430: 4b38         	ldr	r3, [pc, #0xe0]         @ 0x8021514 <image_start+0x11514>
 8021432: 2000         	movs	r0, #0x0
 8021434: e92d 4ff7    	push.w	{r0, r1, r2, r4, r5, r6, r7, r8, r9, r10, r11, lr}
 8021438: 4680         	mov	r8, r0
 802143a: 2005         	movs	r0, #0x5
 802143c: 460f         	mov	r7, r1
 802143e: 9201         	str	r2, [sp, #0x4]
 8021440: f7f0 f918    	bl	0x8011674 <image_start+0x1674> @ imm = #-0xfdd0
 8021444: b108         	cbz	r0, 0x802144a <image_start+0x1144a> @ imm = #0x2
 8021446: 2001         	movs	r0, #0x1
 8021448: e03a         	b	0x80214c0 <image_start+0x114c0> @ imm = #0x74
 802144a: 4c3c         	ldr	r4, [pc, #0xf0]         @ 0x802153c <image_start+0x1153c>
 802144c: 4d3c         	ldr	r5, [pc, #0xf0]         @ 0x8021540 <image_start+0x11540>
 802144e: f8d4 a098    	ldr.w	r10, [r4, #0x98]
 8021452: f8d4 90dc    	ldr.w	r9, [r4, #0xdc]
 8021456: 782e         	ldrb	r6, [r5]
 8021458: f7fe fe86    	bl	0x8020168 <image_start+0x10168> @ imm = #-0x12f4
 802145c: 9b01         	ldr	r3, [sp, #0x4]
 802145e: b2f6         	uxtb	r6, r6
 8021460: b10b         	cbz	r3, 0x8021466 <image_start+0x11466> @ imm = #0x2
 8021462: f7f4 fde9    	bl	0x8016038 <image_start+0x6038> @ imm = #-0xb42e
 8021466: fa1f f088    	uxth.w	r0, r8
