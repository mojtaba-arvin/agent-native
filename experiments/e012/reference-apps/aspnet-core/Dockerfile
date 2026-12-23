ARG SDK_IMAGE
ARG RUNTIME_IMAGE

FROM --platform=linux/amd64 ${SDK_IMAGE} AS build
WORKDIR /src
COPY aspnet-core/E012.AspNetCore.Reference.csproj ./
COPY aspnet-core/packages.lock.json ./
RUN dotnet restore --locked-mode
COPY aspnet-core/ ./
COPY schema/ /src/schema/
RUN dotnet publish E012.AspNetCore.Reference.csproj --configuration Release --no-restore --output /app/publish

FROM --platform=linux/amd64 ${RUNTIME_IMAGE} AS runtime
WORKDIR /app
COPY --from=build /app/publish/ ./
ENV ASPNETCORE_URLS=http://0.0.0.0:8000
EXPOSE 8000
ENTRYPOINT ["dotnet", "E012.AspNetCore.Reference.dll"]
