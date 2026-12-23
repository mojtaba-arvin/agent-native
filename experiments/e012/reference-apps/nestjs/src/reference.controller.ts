import {
  Body,
  Controller,
  Get,
  Headers,
  HttpCode,
  NotFoundException,
  Param,
  Post,
} from "@nestjs/common";
import { CreateItemDto } from "./dto/create-item.dto.js";
import { RebuildDto } from "./dto/rebuild.dto.js";
import { ReferenceService } from "./reference.service.js";

@Controller()
export class ReferenceController {
  constructor(private readonly reference: ReferenceService) {}

  @Get("healthz")
  health(): Promise<{ status: string }> {
    return this.reference.health();
  }

  @Post("v1/items")
  @HttpCode(201)
  create(
    @Headers("authorization") authorization: string | undefined,
    @Headers("idempotency-key") idempotencyKey: string | undefined,
    @Body() body: CreateItemDto,
  ): Promise<{ id: string; title: string; description: string | null }> {
    const principal = this.reference.requirePrincipal(authorization);
    return this.reference.createItem(principal, idempotencyKey, body.title, body.description ?? null);
  }

  @Get("v1/items/:id")
  async show(
    @Headers("authorization") authorization: string | undefined,
    @Param("id") id: string,
  ): Promise<{ id: string; title: string; description: string | null }> {
    const principal = this.reference.requirePrincipal(authorization);
    const item = await this.reference.getItem(principal, id);
    if (!item) throw new NotFoundException({ error: "not_found" });
    return item;
  }

  @Post("v1/items/:id/rebuild")
  @HttpCode(202)
  async rebuild(
    @Headers("authorization") authorization: string | undefined,
    @Headers("idempotency-key") idempotencyKey: string | undefined,
    @Param("id") id: string,
    @Body() _body: RebuildDto,
  ): Promise<{ job_id: string; status: string }> {
    const principal = this.reference.requirePrincipal(authorization);
    const jobId = await this.reference.enqueueRebuild(principal, id, idempotencyKey);
    if (!jobId) throw new NotFoundException({ error: "not_found" });
    return { job_id: jobId, status: "queued" };
  }
}
