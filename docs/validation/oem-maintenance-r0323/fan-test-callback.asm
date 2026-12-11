; r0323 range 0x08015CCC .. 0x08016038
 8015ccc: 4b08         	ldr	r3, [pc, #0x20]         @ 0x8015cf0 <image_start+0x5cf0>
 8015cce: 4a09         	ldr	r2, [pc, #0x24]         @ 0x8015cf4 <image_start+0x5cf4>
 8015cd0: 6819         	ldr	r1, [r3]
 8015cd2: b530         	push	{r4, r5, lr}
 8015cd4: 7810         	ldrb	r0, [r2]
 8015cd6: 4c08         	ldr	r4, [pc, #0x20]         @ 0x8015cf8 <image_start+0x5cf8>
 8015cd8: f501 61fa    	add.w	r1, r1, #0x7d0
 8015cdc: 681d         	ldr	r5, [r3]
 8015cde: 42a9         	cmp	r1, r5
 8015ce0: d905         	bls	0x8015cee <image_start+0x5cee> @ imm = #0xa
 8015ce2: b920         	cbnz	r0, 0x8015cee <image_start+0x5cee> @ imm = #0x8
 8015ce4: 7825         	ldrb	r5, [r4]
 8015ce6: 2d05         	cmp	r5, #0x5
 8015ce8: d1f8         	bne	0x8015cdc <image_start+0x5cdc> @ imm = #-0x10
 8015cea: 2301         	movs	r3, #0x1
 8015cec: 7013         	strb	r3, [r2]
 8015cee: bd30         	pop	{r4, r5, pc}
 8015cf0: 0b20         	lsrs	r0, r4, #0xc
 8015cf2: 2000         	movs	r0, #0x0
 8015cf4: 13cc         	asrs	r4, r1, #0xf
 8015cf6: 2000         	movs	r0, #0x0
 8015cf8: 0013         	movs	r3, r2
 8015cfa: 2000         	movs	r0, #0x0
 8015cfc: e92d 4ff0    	push.w	{r4, r5, r6, r7, r8, r9, r10, r11, lr}
 8015d00: b087         	sub	sp, #0x1c
 8015d02: 4614         	mov	r4, r2
 8015d04: 4a46         	ldr	r2, [pc, #0x118]        @ 0x8015e20 <image_start+0x5e20>
 8015d06: af00         	add	r7, sp, #0x0
 8015d08: 7813         	ldrb	r3, [r2]
 8015d0a: 4606         	mov	r6, r0
 8015d0c: 468a         	mov	r10, r1
 8015d0e: f8c7 d014    	str.w	sp, [r7, #0x14]
 8015d12: 4690         	mov	r8, r2
 8015d14: 2b00         	cmp	r3, #0x0
 8015d16: d148         	bne	0x8015daa <image_start+0x5daa> @ imm = #0x90
 8015d18: 603b         	str	r3, [r7]
 8015d1a: 466b         	mov	r3, sp
 8015d1c: 0102         	lsls	r2, r0, #0x4
 8015d1e: 320a         	adds	r2, #0xa
 8015d20: 08d2         	lsrs	r2, r2, #0x3
 8015d22: eba3 03c2    	sub.w	r3, r3, r2, lsl #3
 8015d26: 469d         	mov	sp, r3
 8015d28: 466d         	mov	r5, sp
 8015d2a: ea4f 0980    	lsl.w	r9, r0, #0x2
 8015d2e: f7fd fdfb    	bl	0x8013928 <image_start+0x3928> @ imm = #-0x240a
 8015d32: eb04 0284    	add.w	r2, r4, r4, lsl #2
 8015d36: eb02 0482    	add.w	r4, r2, r2, lsl #2
 8015d3a: 0064         	lsls	r4, r4, #0x1
 8015d3c: b2e3         	uxtb	r3, r4
 8015d3e: 60bb         	str	r3, [r7, #0x8]
 8015d40: eb05 0309    	add.w	r3, r5, r9
 8015d44: 60fb         	str	r3, [r7, #0xc]
 8015d46: 444b         	add	r3, r9
 8015d48: 613b         	str	r3, [r7, #0x10]
 8015d4a: 444b         	add	r3, r9
 8015d4c: 607b         	str	r3, [r7, #0x4]
 8015d4e: 683b         	ldr	r3, [r7]
 8015d50: 4683         	mov	r11, r0
 8015d52: 461c         	mov	r4, r3
 8015d54: 42a6         	cmp	r6, r4
 8015d56: d002         	beq	0x8015d5e <image_start+0x5d5e> @ imm = #0x4
 8015d58: f898 3000    	ldrb.w	r3, [r8]
 8015d5c: b35b         	cbz	r3, 0x8015db6 <image_start+0x5db6> @ imm = #0x56
 8015d5e: f109 080a    	add.w	r8, r9, #0xa
 8015d62: f1aa 0404    	sub.w	r4, r10, #0x4
 8015d66: f408 68ff    	and	r8, r8, #0x7f8
 8015d6a: f10a 0a0c    	add.w	r10, r10, #0xc
 8015d6e: b2b3         	uxth	r3, r6
 8015d70: 46eb         	mov	r11, sp
 8015d72: ebad 0d08    	sub.w	sp, sp, r8
 8015d76: 4668         	mov	r0, sp
 8015d78: 2200         	movs	r2, #0x0
 8015d7a: b2d1         	uxtb	r1, r2
 8015d7c: 428e         	cmp	r6, r1
 8015d7e: d849         	bhi	0x8015e14 <image_start+0x5e14> @ imm = #0x92
 8015d80: 4619         	mov	r1, r3
 8015d82: 613b         	str	r3, [r7, #0x10]
 8015d84: f7fb fd31    	bl	0x80117ea <image_start+0x17ea> @ imm = #-0x459e
 8015d88: f7fb f9f6    	bl	0x8011178 <image_start+0x1178> @ imm = #-0x4c14
 8015d8c: f844 0f04    	str	r0, [r4, #4]!
 8015d90: 4554         	cmp	r4, r10
 8015d92: 444d         	add	r5, r9
 8015d94: 46dd         	mov	sp, r11
 8015d96: 693b         	ldr	r3, [r7, #0x10]
 8015d98: d1ea         	bne	0x8015d70 <image_start+0x5d70> @ imm = #-0x2c
 8015d9a: e006         	b	0x8015daa <image_start+0x5daa> @ imm = #0xc
 8015d9c: 4b21         	ldr	r3, [pc, #0x84]         @ 0x8015e24 <image_start+0x5e24>
 8015d9e: 781b         	ldrb	r3, [r3]
 8015da0: 2b05         	cmp	r3, #0x5
 8015da2: d108         	bne	0x8015db6 <image_start+0x5db6> @ imm = #0x10
 8015da4: 2301         	movs	r3, #0x1
 8015da6: f888 3000    	strb.w	r3, [r8]
 8015daa: f8d7 d014    	ldr.w	sp, [r7, #0x14]
 8015dae: 371c         	adds	r7, #0x1c
 8015db0: 46bd         	mov	sp, r7
 8015db2: e8bd 8ff0    	pop.w	{r4, r5, r6, r7, r8, r9, r10, r11, pc}
 8015db6: f7fd fdb7    	bl	0x8013928 <image_start+0x3928> @ imm = #-0x2492
 8015dba: 4558         	cmp	r0, r11
 8015dbc: d103         	bne	0x8015dc6 <image_start+0x5dc6> @ imm = #0x6
 8015dbe: f898 3000    	ldrb.w	r3, [r8]
 8015dc2: 2b00         	cmp	r3, #0x0
 8015dc4: d0ea         	beq	0x8015d9c <image_start+0x5d9c> @ imm = #-0x2c
 8015dc6: f7fd fdaf    	bl	0x8013928 <image_start+0x3928> @ imm = #-0x24a2
 8015dca: 4683         	mov	r11, r0
 8015dcc: 2000         	movs	r0, #0x0
 8015dce: f7fd fda5    	bl	0x801391c <image_start+0x391c> @ imm = #-0x24b6
 8015dd2: f845 0024    	str.w	r0, [r5, r4, lsl #2]
 8015dd6: 2001         	movs	r0, #0x1
 8015dd8: f7fd fda0    	bl	0x801391c <image_start+0x391c> @ imm = #-0x24c0
 8015ddc: 68fb         	ldr	r3, [r7, #0xc]
 8015dde: f843 0024    	str.w	r0, [r3, r4, lsl #2]
 8015de2: 2002         	movs	r0, #0x2
 8015de4: f7fd fd9a    	bl	0x801391c <image_start+0x391c> @ imm = #-0x24cc
 8015de8: 693b         	ldr	r3, [r7, #0x10]
 8015dea: f843 0024    	str.w	r0, [r3, r4, lsl #2]
 8015dee: 2003         	movs	r0, #0x3
 8015df0: f7fd fd94    	bl	0x801391c <image_start+0x391c> @ imm = #-0x24d8
 8015df4: 687b         	ldr	r3, [r7, #0x4]
 8015df6: 2100         	movs	r1, #0x0
 8015df8: f843 0024    	str.w	r0, [r3, r4, lsl #2]
 8015dfc: 2032         	movs	r0, #0x32
 8015dfe: 3401         	adds	r4, #0x1
 8015e00: b2e3         	uxtb	r3, r4
 8015e02: 4358         	muls	r0, r3, r0
 8015e04: fb90 f0f6    	sdiv	r0, r0, r6
 8015e08: 68bb         	ldr	r3, [r7, #0x8]
 8015e0a: 4418         	add	r0, r3
 8015e0c: b2c0         	uxtb	r0, r0
 8015e0e: f00a f849    	bl	0x801fea4 <image_start+0xfea4> @ imm = #0xa092
 8015e12: e79f         	b	0x8015d54 <image_start+0x5d54> @ imm = #-0xc2
 8015e14: f855 1022    	ldr.w	r1, [r5, r2, lsl #2]
 8015e18: f840 1022    	str.w	r1, [r0, r2, lsl #2]
 8015e1c: 3201         	adds	r2, #0x1
 8015e1e: e7ac         	b	0x8015d7a <image_start+0x5d7a> @ imm = #-0xa8
 8015e20: 13cc         	asrs	r4, r1, #0xf
 8015e22: 2000         	movs	r0, #0x0
 8015e24: 0013         	movs	r3, r2
 8015e26: 2000         	movs	r0, #0x0
 8015e28: e92d 4ff0    	push.w	{r4, r5, r6, r7, r8, r9, r10, r11, lr}
 8015e2c: 2400         	movs	r4, #0x0
 8015e2e: 4b76         	ldr	r3, [pc, #0x1d8]        @ 0x8016008 <image_start+0x6008>
 8015e30: b09f         	sub	sp, #0x7c
 8015e32: 4f76         	ldr	r7, [pc, #0x1d8]        @ 0x801600c <image_start+0x600c>
 8015e34: 9304         	str	r3, [sp, #0x10]
 8015e36: 4b76         	ldr	r3, [pc, #0x1d8]        @ 0x8016010 <image_start+0x6010>
 8015e38: 703c         	strb	r4, [r7]
 8015e3a: 9305         	str	r3, [sp, #0x14]
 8015e3c: f7fe ff18    	bl	0x8014c70 <image_start+0x4c70> @ imm = #-0x11d0
 8015e40: f005 fe58    	bl	0x801baf4 <image_start+0xbaf4> @ imm = #0x5cb0
 8015e44: f005 fba4    	bl	0x801b590 <image_start+0xb590> @ imm = #0x5748
 8015e48: 233c         	movs	r3, #0x3c
 8015e4a: 4d72         	ldr	r5, [pc, #0x1c8]        @ 0x8016014 <image_start+0x6014>
 8015e4c: 4872         	ldr	r0, [pc, #0x1c8]        @ 0x8016018 <image_start+0x6018>
 8015e4e: 782e         	ldrb	r6, [r5]
 8015e50: 22c0         	movs	r2, #0xc0
 8015e52: 4621         	mov	r1, r4
 8015e54: f850 0026    	ldr.w	r0, [r0, r6, lsl #2]
 8015e58: 9300         	str	r3, [sp]
 8015e5a: 4623         	mov	r3, r4
 8015e5c: f005 fdba    	bl	0x801b9d4 <image_start+0xb9d4> @ imm = #0x5b74
 8015e60: 4620         	mov	r0, r4
 8015e62: 2101         	movs	r1, #0x1
 8015e64: f00a f81e    	bl	0x801fea4 <image_start+0xfea4> @ imm = #0xa03c
 8015e68: 4622         	mov	r2, r4
 8015e6a: 4621         	mov	r1, r4
 8015e6c: 4620         	mov	r0, r4
 8015e6e: f005 fb13    	bl	0x801b498 <image_start+0xb498> @ imm = #0x5626
 8015e72: f008 fc87    	bl	0x801e784 <image_start+0xe784> @ imm = #0x890e
 8015e76: 4621         	mov	r1, r4
 8015e78: 20ff         	movs	r0, #0xff
 8015e7a: f7fd fc9d    	bl	0x80137b8 <image_start+0x37b8> @ imm = #-0x26c6
 8015e7e: 2101         	movs	r1, #0x1
 8015e80: 20ff         	movs	r0, #0xff
 8015e82: f7fd fc99    	bl	0x80137b8 <image_start+0x37b8> @ imm = #-0x26ce
 8015e86: 2102         	movs	r1, #0x2
 8015e88: 20ff         	movs	r0, #0xff
 8015e8a: f7fd fc95    	bl	0x80137b8 <image_start+0x37b8> @ imm = #-0x26d6
 8015e8e: ae06         	add	r6, sp, #0x18
 8015e90: 2103         	movs	r1, #0x3
 8015e92: 20ff         	movs	r0, #0xff
 8015e94: f7fd fc90    	bl	0x80137b8 <image_start+0x37b8> @ imm = #-0x26e0
 8015e98: f7ff ff18    	bl	0x8015ccc <image_start+0x5ccc> @ imm = #-0x1d0
 8015e9c: 4622         	mov	r2, r4
 8015e9e: 4631         	mov	r1, r6
 8015ea0: 2014         	movs	r0, #0x14
 8015ea2: f7ff ff2b    	bl	0x8015cfc <image_start+0x5cfc> @ imm = #-0x1aa
 8015ea6: 783c         	ldrb	r4, [r7]
 8015ea8: 46b8         	mov	r8, r7
 8015eaa: bb5c         	cbnz	r4, 0x8015f04 <image_start+0x5f04> @ imm = #0x56
 8015eac: 4621         	mov	r1, r4
 8015eae: 4620         	mov	r0, r4
 8015eb0: f7fd fc82    	bl	0x80137b8 <image_start+0x37b8> @ imm = #-0x26fc
 8015eb4: 2101         	movs	r1, #0x1
 8015eb6: 4620         	mov	r0, r4
 8015eb8: f7fd fc7e    	bl	0x80137b8 <image_start+0x37b8> @ imm = #-0x2704
 8015ebc: 4f57         	ldr	r7, [pc, #0x15c]        @ 0x801601c <image_start+0x601c>
 8015ebe: 2102         	movs	r1, #0x2
 8015ec0: 4620         	mov	r0, r4
 8015ec2: f7fd fc79    	bl	0x80137b8 <image_start+0x37b8> @ imm = #-0x270e
 8015ec6: 2103         	movs	r1, #0x3
 8015ec8: 4620         	mov	r0, r4
 8015eca: f7fd fc75    	bl	0x80137b8 <image_start+0x37b8> @ imm = #-0x2716
 8015ece: f7ff fefd    	bl	0x8015ccc <image_start+0x5ccc> @ imm = #-0x206
 8015ed2: 7878         	ldrb	r0, [r7, #0x1]
 8015ed4: 4621         	mov	r1, r4
 8015ed6: f7fd fc6f    	bl	0x80137b8 <image_start+0x37b8> @ imm = #-0x2722
 8015eda: 7e78         	ldrb	r0, [r7, #0x19]
 8015edc: 2101         	movs	r1, #0x1
 8015ede: f7fd fc6b    	bl	0x80137b8 <image_start+0x37b8> @ imm = #-0x272a
 8015ee2: f897 0031    	ldrb.w	r0, [r7, #0x31]
 8015ee6: 2102         	movs	r1, #0x2
 8015ee8: f7fd fc66    	bl	0x80137b8 <image_start+0x37b8> @ imm = #-0x2734
 8015eec: f897 0049    	ldrb.w	r0, [r7, #0x49]
 8015ef0: 2103         	movs	r1, #0x3
 8015ef2: f7fd fc61    	bl	0x80137b8 <image_start+0x37b8> @ imm = #-0x273e
 8015ef6: f7ff fee9    	bl	0x8015ccc <image_start+0x5ccc> @ imm = #-0x22e
 8015efa: 2201         	movs	r2, #0x1
 8015efc: a90a         	add	r1, sp, #0x28
 8015efe: 2014         	movs	r0, #0x14
 8015f00: f7ff fefc    	bl	0x8015cfc <image_start+0x5cfc> @ imm = #-0x208
 8015f04: f898 3000    	ldrb.w	r3, [r8]
 8015f08: b14b         	cbz	r3, 0x8015f1e <image_start+0x5f1e> @ imm = #0x12
 8015f0a: f008 fc41    	bl	0x801e790 <image_start+0xe790> @ imm = #0x8882
 8015f0e: f7fe feaf    	bl	0x8014c70 <image_start+0x4c70> @ imm = #-0x12a2
 8015f12: 2200         	movs	r2, #0x0
 8015f14: 4b42         	ldr	r3, [pc, #0x108]        @ 0x8016020 <image_start+0x6020>
 8015f16: 701a         	strb	r2, [r3]
 8015f18: b01f         	add	sp, #0x7c
 8015f1a: e8bd 8ff0    	pop.w	{r4, r5, r6, r7, r8, r9, r10, r11, pc}
 8015f1e: 4841         	ldr	r0, [pc, #0x104]        @ 0x8016024 <image_start+0x6024>
 8015f20: f8df c10c    	ldr.w	r12, [pc, #0x10c]       @ 0x8016030 <image_start+0x6030>
 8015f24: af02         	add	r7, sp, #0x8
 8015f26: ac0a         	add	r4, sp, #0x28
 8015f28: f10d 080c    	add.w	r8, sp, #0xc
 8015f2c: f856 1023    	ldr.w	r1, [r6, r3, lsl #2]
 8015f30: f930 2013    	ldrsh.w	r2, [r0, r3, lsl #1]
 8015f34: 4291         	cmp	r1, r2
 8015f36: db62         	blt	0x8015ffe <image_start+0x5ffe> @ imm = #0xc4
 8015f38: f93c e013    	ldrsh.w	lr, [r12, r3, lsl #1]
 8015f3c: 4571         	cmp	r1, lr
 8015f3e: bfcc         	ite	gt
 8015f40: 2100         	movgt	r1, #0x0
 8015f42: 2101         	movle	r1, #0x1
 8015f44: 55d9         	strb	r1, [r3, r7]
 8015f46: f854 1023    	ldr.w	r1, [r4, r3, lsl #2]
 8015f4a: 2900         	cmp	r1, #0x0
 8015f4c: dd59         	ble	0x8016002 <image_start+0x6002> @ imm = #0xb2
 8015f4e: 428a         	cmp	r2, r1
 8015f50: bfd4         	ite	le
 8015f52: 2200         	movle	r2, #0x0
 8015f54: 2201         	movgt	r2, #0x1
 8015f56: f803 2008    	strb.w	r2, [r3, r8]
 8015f5a: 3301         	adds	r3, #0x1
 8015f5c: 2b04         	cmp	r3, #0x4
 8015f5e: d1e5         	bne	0x8015f2c <image_start+0x5f2c> @ imm = #-0x36
 8015f60: f005 fb16    	bl	0x801b590 <image_start+0xb590> @ imm = #0x562c
 8015f64: 782a         	ldrb	r2, [r5]
 8015f66: 4b30         	ldr	r3, [pc, #0xc0]         @ 0x8016028 <image_start+0x6028>
 8015f68: 2140         	movs	r1, #0x40
 8015f6a: f853 3022    	ldr.w	r3, [r3, r2, lsl #2]
 8015f6e: a80e         	add	r0, sp, #0x38
 8015f70: 4a2e         	ldr	r2, [pc, #0xb8]         @ 0x801602c <image_start+0x602c>
 8015f72: f00f f987    	bl	0x8025284 <image_start+0x15284> @ imm = #0xf30e
 8015f76: 2200         	movs	r2, #0x0
 8015f78: a80e         	add	r0, sp, #0x38
 8015f7a: 4611         	mov	r1, r2
 8015f7c: f005 fcb2    	bl	0x801b8e4 <image_start+0xb8e4> @ imm = #0x5964
 8015f80: 260c         	movs	r6, #0xc
 8015f82: 2400         	movs	r4, #0x0
 8015f84: f8df 90ac    	ldr.w	r9, [pc, #0xac]         @ 0x8016034 <image_start+0x6034>
 8015f88: f8df a0a0    	ldr.w	r10, [pc, #0xa0]        @ 0x801602c <image_start+0x602c>
 8015f8c: 782a         	ldrb	r2, [r5]
 8015f8e: f859 3024    	ldr.w	r3, [r9, r4, lsl #2]
 8015f92: 2140         	movs	r1, #0x40
 8015f94: f853 3022    	ldr.w	r3, [r3, r2, lsl #2]
 8015f98: a80e         	add	r0, sp, #0x38
 8015f9a: 4652         	mov	r2, r10
 8015f9c: fa0f fb86    	sxth.w	r11, r6
 8015fa0: f00f f970    	bl	0x8025284 <image_start+0x15284> @ imm = #0xf2e0
 8015fa4: 465a         	mov	r2, r11
 8015fa6: 2100         	movs	r1, #0x0
 8015fa8: a80e         	add	r0, sp, #0x38
 8015faa: f005 fc9b    	bl	0x801b8e4 <image_start+0xb8e4> @ imm = #0x5936
 8015fae: 5d3b         	ldrb	r3, [r7, r4]
 8015fb0: b123         	cbz	r3, 0x8015fbc <image_start+0x5fbc> @ imm = #0x8
 8015fb2: f818 3004    	ldrb.w	r3, [r8, r4]
 8015fb6: 3300         	adds	r3, #0x0
 8015fb8: bf18         	it	ne
 8015fba: 2301         	movne	r3, #0x1
 8015fbc: aa1e         	add	r2, sp, #0x78
 8015fbe: eb02 0383    	add.w	r3, r2, r3, lsl #2
 8015fc2: 7828         	ldrb	r0, [r5]
 8015fc4: f853 3c68    	ldr	r3, [r3, #-104]
 8015fc8: 465a         	mov	r2, r11
 8015fca: 216e         	movs	r1, #0x6e
 8015fcc: f853 0020    	ldr.w	r0, [r3, r0, lsl #2]
 8015fd0: 3401         	adds	r4, #0x1
 8015fd2: f005 fc87    	bl	0x801b8e4 <image_start+0xb8e4> @ imm = #0x590e
 8015fd6: 360c         	adds	r6, #0xc
 8015fd8: 2c04         	cmp	r4, #0x4
 8015fda: b2b6         	uxth	r6, r6
 8015fdc: d1d6         	bne	0x8015f8c <image_start+0x5f8c> @ imm = #-0x54
 8015fde: 2101         	movs	r1, #0x1
 8015fe0: 2064         	movs	r0, #0x64
 8015fe2: f009 ff5f    	bl	0x801fea4 <image_start+0xfea4> @ imm = #0x9ebe
 8015fe6: 2100         	movs	r1, #0x0
 8015fe8: 2201         	movs	r2, #0x1
 8015fea: 4608         	mov	r0, r1
 8015fec: f005 fa54    	bl	0x801b498 <image_start+0xb498> @ imm = #0x54a8
 8015ff0: f7fe fe68    	bl	0x8014cc4 <image_start+0x4cc4> @ imm = #-0x1330
 8015ff4: f008 fbcc    	bl	0x801e790 <image_start+0xe790> @ imm = #0x8798
 8015ff8: f7fe fe3a    	bl	0x8014c70 <image_start+0x4c70> @ imm = #-0x138c
 8015ffc: e78c         	b	0x8015f18 <image_start+0x5f18> @ imm = #-0xe8
 8015ffe: 2100         	movs	r1, #0x0
 8016000: e7a0         	b	0x8015f44 <image_start+0x5f44> @ imm = #-0xc0
 8016002: 2200         	movs	r2, #0x0
 8016004: e7a7         	b	0x8015f56 <image_start+0x5f56> @ imm = #-0xb2
 8016006: bf00         	nop
 8016008: 0010         	movs	r0, r2
 801600a: 0803         	lsrs	r3, r0, #0x20
 801600c: 13cc         	asrs	r4, r1, #0xf
 801600e: 2000         	movs	r0, #0x0
 8016010: 0018         	movs	r0, r3
 8016012: 0803         	lsrs	r3, r0, #0x20
 8016014: 1398         	asrs	r0, r3, #0xe
 8016016: 2000         	movs	r0, #0x0
 8016018: 0028         	movs	r0, r5
 801601a: 0803         	lsrs	r3, r0, #0x20
 801601c: 0b38         	lsrs	r0, r7, #0xc
 801601e: 2000         	movs	r0, #0x0
 8016020: 0013         	movs	r3, r2
 8016022: 2000         	movs	r0, #0x0
 8016024: a20c         	adr	r2, #48 <image_start+0x6034>
 8016026: 0802         	lsrs	r2, r0, #0x20
 8016028: 0020         	movs	r0, r4
 801602a: 0803         	lsrs	r3, r0, #0x20
 801602c: a214         	adr	r2, #80 <image_start+0x6044>
 801602e: 0802         	lsrs	r2, r0, #0x20
 8016030: a204         	adr	r2, #16 <image_start+0x6038>
 8016032: 0802         	lsrs	r2, r0, #0x20
 8016034: a1f4         	adr	r1, #976 <image_start+0x612c>
 8016036: 0802         	lsrs	r2, r0, #0x20
